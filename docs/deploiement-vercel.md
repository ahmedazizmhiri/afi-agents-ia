# Démonstration en ligne (Vercel)

Vercel sert ici à **montrer le prototype** sur une adresse publique, avec les **données de démonstration**
seulement. La mise en service à l'AFI suit [exploitation.md](exploitation.md) : nginx, systemd, SSO, HTTPS et
sauvegardes.

## Ce qui est déployé

| Fichier | Rôle |
|---|---|
| `index.py` (racine) | Point d'entrée détecté par le préréglage FastAPI de Vercel. Il ajoute `backend/` au chemin Python, place les fichiers d'exécution dans `/tmp/afi`, puis charge `app.main:app` |
| `requirements.txt` (racine) | Renvoie à `backend/requirements.txt` (une seule liste à maintenir) |
| `.python-version` | Python 3.12 |
| `.vercelignore` | Liste d'autorisation : seuls `index.py`, les dépendances, `backend/` et `frontend/` sont envoyés. `backend/data/private`, `backend/var`, les tests, les exports `.sql` et les bases `.db` restent exclus |

Aucune variable d'environnement n'est nécessaire : les réglages par défaut sont ceux de la démonstration (jetons
de démo, sans LLM, voix du navigateur).

## Déployer

**Depuis GitHub (recommandé).** Sur vercel.com, *Add New… → Project*, importer le dépôt, puis *Deploy* sans
rien changer. Seuls les fichiers versionnés sont déployés, donc aucune donnée réelle. Chaque `git push` sur
`main` redéploie.

**En ligne de commande.** `vercel deploy` envoie les fichiers du dossier courant. Pour n'envoyer que les
fichiers versionnés, déployer depuis une copie propre :

```bash
npx vercel login                       # une fois
git archive --prefix=afi-agents-ia/ HEAD | tar -x -C /chemin/temporaire
cd /chemin/temporaire/afi-agents-ia
npx vercel deploy --prod
```

## Limites de la démonstration en ligne

- **Base éphémère** : SQLite dans `/tmp`, propre à chaque instance, recréée à chaque démarrage à froid. Ce qui
  est saisi en ligne disparaît au redémarrage : décisions de supervision, synonymes publiés, journal d'audit,
  avancement saisi. Si deux requêtes d'une même conversation avec Dalila arrivent sur deux instances
  différentes, la seconde ne retrouve pas le contexte de la première.
- **Comptes de démonstration publics** : toute personne qui a l'adresse peut utiliser les jetons de démo, y
  compris `demo-admin`. Les données sont fictives et remises à zéro à chaque démarrage à froid.
- **Voix** : seule la voix du navigateur est disponible. La voix hébergée (Whisper, Piper) demande un serveur de
  l'AFI.
- **Rapport PDF** : sans police système Unicode (cas probable sur Vercel), le rapport utilise une police de
  base. Les signes typographiques y sont remplacés par des équivalents (« - », « <= »), et un rapport demandé en
  arabe est produit en français.
- **Offre Hobby** de Vercel : gratuite, mais réservée à un usage personnel et non commercial. Une mise en ligne
  durable pour l'AFI passe par ses propres serveurs ou une offre payante.
- **Premier affichage** après une période d'inactivité : quelques secondes, le temps de créer la base de
  démonstration.
