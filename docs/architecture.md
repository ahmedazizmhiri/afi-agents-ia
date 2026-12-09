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
