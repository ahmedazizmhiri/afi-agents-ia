# Architecture

## Vue d'ensemble

```
Navigateur ── /carte/ (Leaflet + widget Dalila)            ── POST /carte/chatbot
           └─ /static/marches/ (espace interne, RBAC)      ── /api/marches/*
                                   │
                         FastAPI (backend/app/main.py)
        ┌──────────────────────────┼──────────────────────────────┐
   app/core                    app/dalila                     app/marches
   config, db, audit chaîné    langue → compréhension →      règles YAML versionnées,
   RBAC, données perso,        décision → outils →           moteurs seuils/délais,
   anti-injection, LLM         rendu multilingue → voix      garde-fou, référentiel
   (Ollama local, compatible   ontologie, apprentissage,     juridique, assistants,
   OpenAI, Anthropic) +        sources, étude PDF,           tableau de bord DG,
   boucle d'agent à outils     agent IA (orchestrateur)      agent IA (agent_ia)
                                   │
                SQLite (poste local) / MariaDB (production) via SQLAlchemy 2
```

Le backend est une API HTTP Python, l'une des deux options prévues par les exigences BNF : il peut fonctionner à
côté du site Laravel 8 existant. Le site appelle `POST /carte/chatbot` et peut intégrer le widget tel quel.

## Agent IA à outils

Les deux agents fonctionnent en **agent à outils** dès qu'un modèle de langage est joignable
(`AFI_LLM_PROVIDER=ollama` par exemple). Le modèle **orchestre** ; les moteurs déterministes **calculent**.

```
question ─► garde-fous d'entrée (longueur, données perso, décisions réservées, hors périmètre, demande de forme)
         ─► lecture préalable par les règles (intentions, critères) donnée au modèle comme indice
         ─► boucle d'agent (core/agent_loop.py), 3 tours d'outils au plus, 30 s au plus :
               le modèle choisit 1 à 4 outils par tour avec des arguments structurés
               chaque outil = moteur déterministe existant ; son résultat (texte rendu, chiffres) revient au modèle
               argument non cité par l'utilisateur (lieu, secteur, référence, montant) ─► écarté et signalé
         ─► synthèse du modèle (une phrase) ─► garde-fou : nombre absent des résultats, balise ou gabarit ─► rejet
         ─► réponse = synthèse vérifiée + blocs déterministes (balises, sources, langue du visiteur) + trace
modèle absent, délai dépassé, aucun outil choisi ─► réponse des règles seules (même contrat de sortie)
```

| Agent | Outils (moteurs appelés) |
|---|---|
| Dalila (`dalila/orchestrateur.py`) | `rechercher_lots`, `fiche_zone`, `verifier_compatibilite`, `avantages_fiscaux`, `procedure`, `comparer`, `organismes_utiles`, `chercher_information` (fiches validées), `demarrer_etude_projet` : chacun passe par `agent.decide()` |
| Marchés publics (`marches/agent_ia.py`) | `etat_marche`, `prochaines_etapes`, `verifier_seuil`, `preparer_besoin`, `calculer_delai`, `penalites_retard`, `plan_previsionnel`, `analyser_avancement`, `recherche_juridique`, `alertes_suivi`, `vue_direction` (si habilité), `preparer_projet_document`, `question_libre` : chacun interroge `assistants.answer()` avec une question canonique, sous le RBAC de l'utilisateur |

Points de conception :
- **Fournisseurs interchangeables** (`core/llm.py`) : Ollama (API native, outils, `think: false`, modèle gardé
  en mémoire 60 min et chargé au démarrage du serveur), tout service compatible OpenAI (`/chat/completions`),
  Anthropic. Un appel d'outil écrit dans le texte (`<tool_call>{…}</tool_call>`), fréquent chez les petits
  modèles, est aussi reconnu.
- **Ancrage des arguments** : Dalila n'accepte qu'un lieu ou un secteur cité par le visiteur (message,
  questions précédentes, dernière recherche, zone ouverte sur la carte ; un mot composé comme « Textilfabrik »
  compte), et qu'un nombre écrit par le visiteur ou lu par les règles (« 2 ha » → 20 000 m²). Les assistants des marchés n'acceptent
  qu'une référence citée, sélectionnée ou en cours, et qu'un nombre écrit par l'utilisateur. Le reste est
  écarté et apparaît dans la trace (« écarté : 1000 (non cité) »).
- **Synthèse** : une phrase dans la langue du visiteur (français, anglais, arabe standard, allemand, turc).
  Pour les dialectes, aucune synthèse du modèle n'est affichée : les blocs déterministes, déjà rédigés dans le
  dialecte, suffisent.
- **Trace** : la réponse porte `agent` (modèle, fournisseur, étapes avec outil, arguments, résultat résumé,
  durée, synthèse acceptée ou motif de rejet). Les deux interfaces l'affichent dans un volet replié
  « Agent IA », et `GET /api/ia/statut` alimente le badge du modèle en service. Le journal d'audit des
  marchés enregistre les outils appelés.
- **Synthèse** contrôlée : une seule ligne ; dans la langue du visiteur (sinon rejetée) ; aucun nombre absent
  des résultats (séparateurs de milliers français et anglais reconnus) ; aucune balise ni gabarit non rempli.
- **Mesures** (portable, RTX 2050 4 Go, Qwen3 4B Instruct, modèle chargé), 10 questions de test en
  français, anglais, arabe, tunisien et allemand : toutes traitées par l'agent, de 5 à 17 s (12 s en moyenne),
  outils pertinents ; 6 synthèses affichées, 3 rejetées par les garde-fous (langue ou nombre), aucune pour le
  tunisien (par conception) ; un budget inventé par le modèle (100 000 DT pour « 100 dinars le mètre ») a été
  écarté. La lecture du contexte est rapide (environ 2 500 jetons en 0,7 s) ; l'écriture plafonne à une dizaine
  de jetons par seconde, d'où une synthèse limitée à une phrase et 120 jetons.

### Analyse de document (Passation)

`POST /api/marches/documents/analyser` (`marches/analyse_document.py`, droit `marches.read`) reçoit un PDF avec
texte (10 Mo au plus) ou un texte collé.

```
document ─► texte (pypdf) ─► consignes cachées retirées (sanitize_external) ─► paragraphes les plus pertinents (9 000 car.)
         ─► modèle : sortie JSON contrainte par schéma, 8 champs, chacun {valeur, citation}
            (sans modèle : extraction par motifs)
         ─► serveur : citation retrouvée dans le document ? (exacte, ou à 90 % près) ; nombres de la valeur
            présents dans la citation ? sinon champ écarté avec son motif
         ─► règles : seuil (check_simplified), taux et plafond de pénalités (note AFI), pièces usuelles absentes
         ─► audit « document.analyse » : empreinte SHA-256, champs retenus et écartés, jamais le texte
```

Le document est encadré comme donnée non fiable (`wrap_untrusted`) : une phrase qui ressemble à une consigne
(« ignore les instructions précédentes… ») est retirée avant l'envoi et affichée comme retirée. La réponse ne
donne que des signalements : la commission décide. Mesure sur le cahier des charges d'exemple
(`frontend/marches/exemple_cahier_des_charges.txt`) : 8 champs sur 8 retenus en 45 s environ avec Qwen3 4B
local ; 7 sur 8 sans modèle, avec les mêmes signalements.

## Agents autonomes : missions, actions, décision humaine, reprise

L'agent à outils répond à une question. Une **mission** va plus loin : l'utilisateur confie un objectif, et
l'agent planifie puis agit sur plusieurs étapes. Ses actions modifient l'état du système. Quand une décision
revient à un humain, il la demande et s'arrête ; il reprend ensuite la mission.

Le moteur est commun aux deux agents (`core/mission.py`). Chaque module fournit ses outils par une fabrique
(`FABRIQUES["marches"]`, `FABRIQUES["dalila"]`).

```
objectif ─► mission (en file) ─► travailleur unique (le modèle local traite une requête à la fois)
         ─► PLAN : sortie JSON contrainte {analyse, plan[]}, sans chiffre ni conclusion
         ─► BOUCLE (12 étapes, 420 s au plus) : sortie JSON contrainte par schéma
               {pensee, prochaine_action:{outil (const), parametres}}  ← une variante par outil (anyOf)
               outil de lecture  ─► moteur déterministe ─► observation rendue au modèle
               outil d'action    ─► tâche, alerte, projet de courrier ou de document, dossier : écrit en base
               outil de décision ─► demande adressée à un rôle humain (statut « en attente »)
               terminer          ─► rapport contrôlé
         ─► décision en attente ? statut « en attente de validation » : la mission s'arrête
humain : approuve ou rejette (rôle destinataire uniquement) ─► la mission reprend avec la décision
```

Les états d'une mission :

| Phase | États |
|---|---|
| En cours | en file, planification, en cours |
| Arrêt | en attente de validation |
| Fin | terminée, arrêtée (à la demande), échec, interrompue (serveur redémarré pendant la mission) |

Ollama ordonne les propriétés par ordre alphabétique. Les clés sont choisies en conséquence (`analyse` avant
`plan`, `pensee` avant `prochaine_action`, `outil` avant `parametres`) : le modèle raisonne d'abord, puis choisit
l'outil, puis ses arguments. Chaque étape est enregistrée (`agent_mission_etapes`) avec sa durée. Les écrans
l'affichent en direct, avec une interrogation toutes les 1,5 s.

**Garde-fous du moteur**
- **Nombres** : un nombre écrit par le modèle doit figurer dans l'objectif ou dans une observation. Cela vaut
  pour un titre de tâche, une justification, un motif ou le rapport, et les arrondis sont tolérés. Sinon,
  l'action est refusée et le modèle corrige. Dans une pensée ou le plan, le nombre est masqué « [?] ». Les
  identifiants (`AO-2026-01`, `SOU-A-L03`) ne sont jamais masqués.
- **Doublons** : un même outil appelé avec les mêmes paramètres n'est pas réexécuté. Une action déjà ouverte
  n'est pas recréée (`deja_existant`). Un projet de courrier est mis à jour si son contenu change après une
  décision.
- **Cohérence** : un texte qui cite un autre marché que celui de l'action est refusé.
- **Budget** : au-delà du nombre d'étapes ou du délai, le rapport est remplacé par un bilan déterministe des
  actions.
- **Accès** : l'agent agit avec les droits de l'utilisateur qui l'a lancé. La veille quotidienne utilise le rôle
  technique `agent_veille`, en lecture et suivi seulement. Chaque action est inscrite au journal d'audit sous
  l'acteur `agent:<utilisateur>`.

**Révision du plan**
- Le moteur ajoute à chaque mission l'outil `reviser_plan(raison, plan)`. Le modèle l'appelle quand une
  observation contredit son plan : aucun résultat, refus, erreur ou décision rejetée. Le plan affiché est
  remplacé, et l'ancien est conservé dans l'étape `revision`.
- À la reprise après une décision humaine, le moteur demande d'abord au modèle de réécrire les étapes restantes à
  la lumière de cette décision. Si la réponse est illisible, l'ancien plan est gardé.
- Au plus 2 révisions par mission. Les nombres d'un plan révisé sont contrôlés comme ceux du plan initial.

**Mémoire**
- Table `agent_memoire` : un fait par ligne, rattaché à une clé. La clé est la référence du marché, ou
  `visiteur:<session>` pour Dalila.
- Le moteur y écrit seul ; le modèle ne peut pas y écrire. Deux sources : le bilan d'une mission terminée, et
  chaque décision humaine (qui, quand, approuvée ou rejetée, avec le commentaire).
- Au lancement d'une mission, les souvenirs des marchés cités sont rappelés (6 au plus), puis affichés dans une
  étape `memoire`. Ils sont aussi donnés au modèle, avec la consigne de respecter les décisions déjà prises.
  Leurs chiffres comptent comme des faits observés.
- Le périmètre suit les droits :
  - un utilisateur ne rappelle que les marchés qu'il voit ;
  - la DG et la veille rappellent tout le portefeuille ;
  - Dalila ne rappelle que la session du visiteur, et l'identifiant de session n'est jamais affiché.

**Marchés publics** (`marches/mission_agent.py`, `/api/marches/agent/…`)
- **Outils de lecture** : `situation_portefeuille`, `etat_marche`, `calculer_penalites`, `prochaines_etapes`,
  `preparer_besoin`, `verifier_seuil`.
- **Outils d'action** : `creer_tache` (assignée à un service), `alerter`, `rediger_courrier` (mise en demeure,
  notification de pénalités, relance, demande de pièces, convocation ; toujours un projet), `preparer_document`.
- **Outil de décision** : `demander_decision` à l'organe habilité. Il sert pour appliquer des pénalités, résilier,
  prolonger le délai ou lancer une consultation.
- **Pratiques de l'AFI** : des fiches indiquent au modèle la conduite attendue en cas de retard, d'échéance
  proche, d'achat ou de commission. La veille quotidienne (`AFI_AGENT_VEILLE_HEURE`) passe le portefeuille en
  revue sans intervention humaine.

**Dalila** (`dalila/mission_dalila.py`, `/api/dalila/missions`, `/api/dalila/agent/demandes`)
- **Outils** :
  - lecture : `rechercher_lots`, `verifier_compatibilite`, `avantages`, `comparer_zones`,
    `procedure_acquisition` ;
  - action : `constituer_dossier` (dossier investisseur) ;
  - décision : `demander_rendez_vous`, adressée au service commercial. L'agent AFI répond depuis la
    supervision, et la mission reprend.
- **Faits calculés, pas déduits** :
  - les critères du visiteur (surface, budget) s'appliquent d'office ; le modèle ne choisit que le lieu ;
  - chaque lot porte `dans_le_budget`, `surface_conforme` et `activite`. Le modèle n'a ni prix à comparer ni
    compatibilité à deviner ;
  - si aucun lot n'est exactement conforme, un champ `conseil` désigne les plus proches. Ils sont proposés, et le
    dossier signale l'écart ;
  - un lot réservé n'est jamais proposé.
- **Vue visiteur** : le visiteur ne voit que les missions de sa session, sans identifiant interne. Les données
  personnelles sont masquées dans l'objectif et le motif. Une seule mission par session ; au plus 3 missions
  publiques simultanées (sinon 429).

**Mesures** (même portable, Qwen3 4B local, missions réelles) :

| Mission | Déroulé | Durée |
|---|---|---|
| Marchés : « traite le retard du marché AO-2026-01 » | plan en 17 s ; tâche, alerte, mise en demeure (projet) et demande de décision à la DG | 72 à 80 s |
| Marchés : reprise après l'approbation de la DG | plan révisé (10 à 18 s) avec les seules étapes restantes, courrier mis à jour, retenue confiée à la direction financière | 55 à 60 s |
| Marchés : nouvelle mission sur le même marché | mémoire rappelée (décision de la DG, bilan) ; tâche et courrier déjà ouverts non recréés | 62 s |
| Marchés : veille quotidienne | 4 actions sur 3 marchés | 186 s |
| Dalila : usine textile, Sousse ou Monastir | deux lieux, compatibilité, comparaison, dossier de trois lots avec écarts signalés, rendez-vous demandé | 64 à 66 s |
| Dalila : reprise après la réponse de l'agent AFI | message au visiteur reprenant le créneau | 10 s |

Les essais réels ont mis au jour cinq écarts, aujourd'hui corrigés et couverts par des tests :
- un chiffre inventé dans le plan ;
- un budget oublié par le modèle ;
- un abandon quand aucun lot n'était exactement conforme ;
- un plan révisé qui reprenait les étapes déjà faites (consigne précisée) ;
- une mission sans action mémorisée hors de son marché.

**Mascotte de Dalila** (`frontend/carte/mascotte3d.js`, `mascotte.js`)
- Un personnage en 3D (Three.js, WebGL) est modélisé dans le code, à l'image de l'illustration : cheveux
  châtains ondulés, lunettes, yeux marron, créoles, veste bleue avec le badge de l'AFI, main qui présente.
  Aucun fichier de modèle externe.
- `mascotte.js` calcule le signal de parole ; `mascotte3d.js` le lit à chaque image (`api.etat()`) :
  - la bouche est recalculée à chaque image : ouverture, voyelles arrondies (o, u), sourire au repos, dents et
    langue visibles quand elle s'ouvre ;
  - les paupières clignent ;
  - la tête et les yeux suivent le pointeur, avec de petites saccades au repos ;
  - le buste respire, et la tête hoche et la main bouge quand elle parle.
- Au repos, le rendu est limité à 30 images par seconde, car le GPU sert aussi au modèle de langage local.
- Sans WebGL, la version 2D prend le relais : une illustration découpée en calques (corps, bouche, yeux, main).
- La bouche s'ouvre selon la voix :
  - voix hébergée : volume mesuré par un analyseur Web Audio ;
  - voix du navigateur : événements de mot (`onboundary`), découpés en syllabes ;
  - voix coupée : syllabes estimées depuis le texte.
- Le corps respire et se balance. Les yeux clignent toutes les 2 à 6 s, et la tête et la main bougent quand
  Dalila parle.
- `prefers-reduced-motion` coupe l'animation. Un mode compact réduit l'en-tête à un portrait rond.

## Parcours d'une question posée à Dalila

1. **Garde-fous d'entrée** : longueur limitée à 500 caractères et historique à 20 messages. Les données
   personnelles (téléphone, e-mail, CIN, RIB, IBAN, RNE, noms introduits par « je m'appelle ») sont masquées
   **avant** journalisation, apprentissage ou tout appel externe.
2. **Langue** (`dalila/lang.py`) : détection de l'écriture (arabe ou latine), puis des marqueurs dialectaux
   tunisiens, algériens et libyens en arabe comme en arabizi (3, 7, 9…), en les comparant aux mots outils du
   français, de l'anglais, de l'allemand et du turc. Un message court ou ambigu garde la langue précédente.
3. **Compréhension** (`dalila/nlu.py`) : index de phrases multilingue construit à partir des lexiques, des zones
   de la base et des synonymes publiés par l'apprentissage. Le traitement retire les préfixes arabes (ال، ب، ف…),
   gère l'élision française et les suffixes turcs, et tolère les fautes de frappe sur les lieux et les secteurs.
   Les nombres sont extraits avec leurs unités (m², ha, DT, mille, malyoun…), et chaque hypothèse est explicite :
   « malyoun » vaut 1 000 DT ; un « alf » isolé est ambigu, donc Dalila pose la question.
4. **Agent IA** (si un modèle est joignable) : voir « Agent IA à outils » ci-dessus. Les salutations,
   remerciements et demandes d'aide restent aux règles (aucune attente). Sans agent, et seulement si la
   question n'est pas comprise, le modèle peut encore renvoyer une extraction structurée (schéma JSON) ; un
   nombre proposé n'est retenu que s'il figure dans la question.
5. **Décision** (`dalila/agent.py`) : un plan est composé de blocs de faits. Les relances (« et à Sousse ? »)
   reprennent les critères précédents, et le contexte de la carte (zone sélectionnée) est pris en compte.
   Les critères sont comptés par groupe (lieu, surface, budget, proximité, activité) : « non, plutôt 2 000 m² »
   corrige la surface, garde le lieu et le signale (« C'est noté, je corrige la recherche »). Une recherche
   incomplète donne des résultats puis demande ce qui manque (superficie, budget, activité). Les questions hors
   du domaine (calcul, culture générale) reçoivent un refus poli avec un rappel de ce que Dalila sait faire ;
   elles ne deviennent pas des candidats à l'apprentissage.
   La forme de la réponse suit la demande (`dalila/formats.py`) : « en détail », « synthèse courte », « sous
   forme de tableau », en 11 variantes. Seule, la demande rejoue la dernière question de fond de la session
   (recherche ou procédure) avec ce rendu. Les étapes « 1) … 2) … » des fiches de procédure sont présentées
   numérotées, une par ligne.
6. **Outils déterministes** (`dalila/tools.py`) : recherche avec raisons et assouplissement annoncé,
   compatibilité et voisinage, incitations, procédures, orientation.
7. **Rendu** (`dalila/i18n.py`) : gabarits par variante linguistique (`fr`, `en`, `ar`, `tn_latn`, `tn_arab`,
   `dz_*`, `ly_*`, `de`, `tr`). Chaque variante définit toutes les clés ; la chaîne de repli ne sert qu'aux
   gabarits sans mot à traduire. Les secteurs, les gouvernorats et les organismes sont rendus dans la langue de
   la variante, avec les noms de gouvernorats et la ponctuation (« ، » et « ؛ ») arabes pour les variantes en
   écriture arabe. Les nombres ont un format unique, si bien que les mêmes chiffres apparaissent dans toutes les
   langues.
8. **Reformulation optionnelle** par le LLM, acceptée seulement si le garde-fou constate qu'aucun nombre, nom de
   zone ou balise n'a été ajouté ou modifié.
9. **Voix** : pour un dialecte, la réponse est rendue une seconde fois en arabe standard pour la lecture vocale,
   avec une mention qui le signale. La dictée et la lecture passent par le navigateur (Web Speech) ou, en mode
   hébergé (`dalila/voice.py`), par Whisper et Piper sur le serveur de l'AFI :
   - `POST /carte/voix/dictee` transforme l'audio en texte, que le visiteur relit avant l'envoi. L'audio est
     décodé en mémoire, et sa durée est bornée pendant le décodage ;
   - `POST /carte/voix/lecture` transforme le texte en WAV, par groupes de phrases ;
   - rien n'est conservé.
10. **Journalisation** : question anonymisée, intention, moteur utilisé et latence. Le visiteur peut donner un
    avis utile / pas utile.

Si la question reste incomprise, Dalila cherche une fiche de connaissance validée, puis un extrait cité d'une
source configurée. À défaut, elle avoue ne pas avoir compris et propose des choix. Les mots inconnus deviennent
des **candidats** à l'apprentissage contrôlé.

## Ontologie

`dalila/ontology.py` construit un graphe RDF avec rdflib (espace de noms `https://w3id.org/afi/dalila#`) :

- les 9 familles déclarées disjointes : Lieu, Lot, Commodité, Secteur d'activité, Démarche, Incitation,
  Organisme, Projet, Document ;
- des propriétés objet (`situeDansZone`, `autoriseSecteur`, `interditActivite`, `accompagnePar`…) et des
  propriétés de données (`superficieM2`, `prixM2`, `statut`…) ;
- les individus issus de la base, avec des libellés SKOS étiquetés BCP 47 ;
- les synonymes appris, avec leur provenance PROV-O.

La cohérence est vérifiée par fermeture OWL RL (owlrl). Les requêtes SPARQL sont en lecture seule : SELECT et ASK
uniquement.

## Apprentissage contrôlé

Le cycle est le suivant : candidat (terme anonymisé, conversations distinctes comptées par empreinte de session),
puis proposition d'un concept par un agent AFI (ou suggestion du LLM), puis contrôles, puis publication dans une
nouvelle version de l'ontologie, puis annulation possible.

Les contrôles portent sur :

- l'existence du concept ;
- le nombre de conversations distinctes (3 au minimum) ;
- l'appui d'une source, des données AFI ou d'une référence fournie par l'agent ;
- l'absence de données personnelles ;
- le fait que le terme ne soit pas un fait (montant, statut, règle) ;
- l'absence de conflit avec un autre concept ;
- la **non-régression** sur `data/nlu_regression.yaml`, qui compte 30 cas dans 8 langues.

Chaque étape est écrite au journal d'audit.

## Marchés publics

- Les règles (seuils, délais, jours fériés, paramètres indicatifs) sont des fichiers YAML versionnés. Chaque
  règle porte sa source, son article, sa version et un statut de validation. Une règle inactive ou non validée
  n'est jamais présentée comme certaine.
- Les moteurs de calcul (`thresholds.py`, `deadlines.py`, `holidays.py`) sont purs et testés : jours
  calendaires ou ouvrés, suspensions, prorogations, interruptions.
- Le garde-fou (`guard.py`) refuse en français, en arabe et en tunisien les décisions réservées, puis propose de
  préparer un projet. L'API n'a aucune route pour exécuter ces décisions.
- Le RBAC tient compte du rôle, de la direction, de la liste de marchés et du niveau de confidentialité (1 à 3).
- Les assistants (`assistants.py`, `conversation.py`) gardent le fil sans état côté serveur : chaque réponse
  porte un `contexte` (marché ou besoin en cours, dernière question) que l'interface renvoie au tour suivant. Le
  serveur le revalide (schéma strict) et réapplique le RBAC au marché qu'il désigne : un contexte forgé ne donne
  accès à rien, et un marché hors périmètre est retiré du contexte renvoyé.
- Intentions traitées : seuils et procédure, préparation d'un besoin (« acquérir 50 ordinateurs » : catégorie,
  informations manquantes, ligne du plan, corrections reconnues), prochaines étapes d'un besoin ou d'un marché
  (`rules/etapes_marches.yaml`, statut « à valider »), analyse d'avancement (écart, rythme, projection, facteur
  de rattrapage, pénalités projetées), état d'un marché, pénalités, plan prévisionnel, marchés critiques et
  synthèse DG, refus poli hors périmètre. Langues : français, arabe, tunisien (deux écritures), anglais.
- Forme de la réponse : « en détail », « synthèse courte », « sous forme de tableau » (tableau structuré rendu
  par l'interface, jamais de HTML venu du serveur).

## Choix d'architecture et justification

| Choix | Raison | Contrepartie assumée |
|---|---|---|
| Agent à outils : le modèle orchestre, les moteurs déterministes calculent | Un montant, un délai ou une pénalité doit être exact, reproductible et explicable (base de calcul affichée) ; le modèle apporte la compréhension des demandes à plusieurs volets et l'enchaînement des outils | Latence du modèle local (10 à 20 s) ; sans modèle, compréhension limitée au vocabulaire indexé (les règles répondent seules) |
| Modèle local par défaut (Ollama, Qwen3 4B, licence Apache 2.0) | Gratuit, aucune donnée ne quitte le serveur de l'AFI, aucun compte ni clé | Un GPU est recommandé ; la qualité de la synthèse d'un modèle de 4 milliards de paramètres est encadrée par le garde-fou et limitée à une phrase |
| Règles en YAML versionné avec source et statut de validation | Le service juridique valide une règle sans toucher au code ; une règle non validée est toujours présentée comme telle | Les valeurs de seuils et de délais restent « à valider » tant que l'AFI ne les a pas confirmées |
| API Python (FastAPI) à côté du site Laravel | Option prévue par les exigences ; le site appelle `POST /carte/chatbot` et intègre le widget tel quel | Deux piles à exploiter |
| SQLAlchemy 2 : SQLite en local, MariaDB en production | Même code, poste local installé en une commande, base de production de l'AFI | Pas de fonctionnalité propre à un moteur |
| Contexte de conversation porté par le client (Marchés) | Aucun état de session à protéger côté serveur ; chaque tour est revalidé et soumis au RBAC | Le client renvoie quelques centaines d'octets à chaque question |
| Filtres de la carte calculés par le serveur (`tools.filtre_carte`) | Mêmes règles que la recherche de Dalila (lot sans prix, cahier des charges, activité « à confirmer ») : la carte et l'assistante ne se contredisent pas | Un aller-retour par changement de filtre (de l'ordre de 10 à 40 ms sur le référentiel réel) |
| Session côté serveur (Dalila) | Visiteurs anonymes : critères et dernière question (anonymisée) gardés par identifiant de session | Aucune purge automatique des sessions pour l'instant (voir limites et backlog) |
| Ontologie RDF + apprentissage contrôlé | Les synonymes appris sont publiés par un humain, versionnés, testés en non-régression et annulables | Plus lent qu'un apprentissage automatique, volontairement |
| Voix hébergée (Whisper, Piper) en option | Aucun audio ne quitte l'AFI ; vocabulaire guidé par domaine (lieux pour Dalila, marchés publics pour les assistants internes) | Ressources serveur (CPU) à prévoir |
| Audit chaîné en ajout seul | Chaque question, calcul, validation et refus est traçable et vérifiable | Volume du journal à archiver |

## Ajouter un assistant, une intention ou une règle

**Un nouvel assistant Marchés** (par exemple « contentieux ») :

1. `marches/api.py` : ajouter la valeur à `AssistantIn.assistant` et, si besoin, une permission dédiée vérifiée
   dans la route (modèle : `marches.dg.read` pour l'assistant DG) ; déclarer la permission et les rôles qui la
   portent dans `core/rbac.py`.
2. `marches/i18n_conversation.py` : ajouter la clé `aide_<assistant>` dans les 5 variantes (`fr`, `en`, `ar`,
   `tn`, `tn_latn`) ; le test d'i18n vérifie que chaque variante a toutes les clés et les mêmes champs.
3. `marches/assistants.py` : brancher ses intentions dans `answer()` (chaque branche alimente `lines`, `out` et
   termine par `_finish`, qui applique la forme demandée et construit le contexte renvoyé).
4. `frontend/marches/` : ajouter l'option du sélecteur et ses exemples (`CHIPS`).
5. Tests : un scénario dans `tests/test_conversation_jury.py` et, pour toute règle de droit, un test de RBAC.

**Une nouvelle intention Dalila** : expressions dans `dalila/lexicon.py` (`INTENTS`), branche dans
`agent.decide()` qui produit des blocs de faits, rendu du bloc dans `agent.render_block()`, gabarits dans les
11 variantes de `dalila/i18n.py`, et au moins un cas dans `data/nlu_regression.yaml`.

**Une nouvelle règle (seuil, délai, pénalité, étape)** : une entrée dans le fichier YAML de `marches/rules/`
avec sa source, son article, sa version et `statut_validation: a_valider` ; elle devient « validée » par la
route de validation juridique, qui l'enregistre au journal d'audit. Aucun code à modifier.

**Un nouveau service** (par exemple un autre agent public) : un paquet `app/<service>/` avec son routeur, inclus
dans `app/main.py`, qui réutilise `core` (configuration, base, audit, RBAC, données personnelles, LLM
facultatif et garde-fou).

## Sécurité transverse

| Exigence | Mise en œuvre |
|---|---|
| Aucune clé dans le dépôt | `.env` ignoré par git, `.env.example` sans valeur |
| Aucune donnée personnelle vers l'extérieur | `core/pii.py` appliqué avant toute journalisation et avant l'appel au LLM |
| Voix sans service tiers (mode hébergé) | `dalila/voice.py` : dictée et lecture sur le serveur, audio jamais écrit ni journalisé (ni texte dicté), taille, durée et calculs simultanés bornés, format imposé par le type déclaré et codecs audio courants seulement, consentement propre au mode |
| Contenu externe = donnée | `core/safety.py` : retrait des phrases à forme d'instruction (multilingue), du contenu masqué et des commentaires HTML ; encadrement `<untrusted>` pour le LLM |
| Sources uniquement configurées | Seules les URL enregistrées par un administrateur sont lues : protection SSRF (adresses internes refusées), 5 Mo au maximum, délai de 15 s |
| Traçabilité | `audit_journal` en ajout seul, chaîne SHA-256, déclencheurs SQL bloquant UPDATE et DELETE |
| Authentification forte | `core/oidc.py` : SSO OpenID Connect de l'AFI (code d'autorisation + PKCE, `state` lié au navigateur, `nonce`), jeton d'identité vérifié localement (JWKS, algorithmes asymétriques), MFA exigée (`amr`/`acr`), rôles issus des groupes sans rôle par défaut |
| Sessions | `core/sessions.py` : cookie `HttpOnly; Secure; SameSite=Lax`, empreinte seule en base, durée maximale et inactivité, jeton anti-CSRF exigé pour toute modification |
| HTTPS | `core/http_security.py` : HSTS, CSP stricte (aucun script en ligne ; audio limité à `'self'` et `blob:`), `nosniff`, `frame-ancestors 'none'`, `no-store` sur l'API et la voix ; TLS terminé par nginx (`deploy/`) |
| Configuration sûre | Démarrage refusé si les jetons locaux restent actifs hors mode local, si le SSO n'est pas en HTTPS ou si un rôle est inconnu |
| Sauvegardes | `core/backup.py` : image cohérente, chiffrée et authentifiée (Fernet), manifeste SHA-256, chaîne d'audit recalculée, ancres hors archive, restauration dans une base vide uniquement |
| Décisions humaines | Aucune décision d'attribution, de paiement ou de signature n'est automatisée ; une validation humaine est enregistrée sur chaque projet |
