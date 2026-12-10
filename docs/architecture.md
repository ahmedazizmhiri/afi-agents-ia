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
   optionnel + garde-fou       ontologie, apprentissage,     juridique, assistants,
                               sources, étude PDF            tableau de bord DG
                                   │
                SQLite (démo) / MariaDB (production) via SQLAlchemy 2
```

Le backend est une API HTTP Python, l'une des deux options prévues par les exigences BNF : il peut fonctionner à
côté du site Laravel 8 existant. Le site appelle `POST /carte/chatbot` et peut intégrer le widget tel quel.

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
4. **LLM optionnel** : seulement si la question n'est pas comprise et qu'un fournisseur est configuré. Le modèle
   reçoit le texte anonymisé et renvoie une extraction structurée (schéma JSON). Un nombre proposé n'est retenu
   que s'il figure dans la question.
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
| Moteurs déterministes, LLM facultatif | Un montant, un délai ou une pénalité doit être exact, reproductible et explicable (base de calcul affichée). Le prototype fonctionne sans clé ni réseau. | Compréhension limitée au vocabulaire indexé ; le LLM, s'il est activé, ne sert qu'à extraire ou reformuler, sous garde-fou |
| Règles en YAML versionné avec source et statut de validation | Le service juridique valide une règle sans toucher au code ; une règle non validée est toujours présentée comme telle | Les valeurs de seuils et de délais restent « à valider » tant que l'AFI ne les a pas confirmées |
| API Python (FastAPI) à côté du site Laravel | Option prévue par les exigences ; le site appelle `POST /carte/chatbot` et intègre le widget tel quel | Deux piles à exploiter |
| SQLAlchemy 2 : SQLite en démo, MariaDB en production | Même code, démo installable en une commande, base de production de l'AFI | Pas de fonctionnalité propre à un moteur |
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
| Configuration sûre | Démarrage refusé si les jetons de démonstration restent actifs hors mode démo, si le SSO n'est pas en HTTPS ou si un rôle est inconnu |
| Sauvegardes | `core/backup.py` : image cohérente, chiffrée et authentifiée (Fernet), manifeste SHA-256, chaîne d'audit recalculée, ancres hors archive, restauration dans une base vide uniquement |
| Décisions humaines | Aucune décision d'attribution, de paiement ou de signature n'est automatisée ; une validation humaine est enregistrée sur chaque projet |
