# Démonstration en ligne (Vercel)

Vercel sert ici à **montrer le prototype** sur une adresse publique, avec les **données de démonstration**
seulement. La mise en service à l'AFI suit [exploitation.md](exploitation.md) : nginx, systemd, SSO, HTTPS et
sauvegardes.

## Ce qui est déployé

| Fichier | Rôle |
|---|---|
| `index.py` (racine) | Point d'entrée détecté par le préréglage FastAPI de Vercel. Il ajoute `backend/` au chemin Python, place les fichiers d'exécution dans `/tmp/afi`, puis charge `app.main:app` |
| `requirements.txt` (racine) | Mêmes dépendances que `backend/requirements.txt`, sans le serveur uvicorn. L'analyseur de Vercel ne suit pas les inclusions `-r` ; un test vérifie que les deux listes concordent |
| `.python-version` | Python 3.12 |
| `.vercelignore` | Fichiers jamais envoyés : `backend/data/private`, `backend/var`, exports `.sql`, bases `.db`, tableurs, PDF, `.env`. Vercel inclut tout le dossier dans la fonction : si l'un de ces fichiers s'y trouve, le déploiement échoue au lieu de l'envoyer |

Aucune variable d'environnement n'est nécessaire : les réglages par défaut sont ceux de la démonstration (jetons
de démo, sans LLM, voix du navigateur). Le modèle local (Ollama) n'est pas joignable depuis Vercel : en ligne,
les réponses viennent des règles seules (badge « IA : règles seules »). Pour y montrer l'agent, définir dans
les variables d'environnement du projet Vercel `AFI_LLM_PROVIDER=openai`, `AFI_LLM_BASE_URL`, `AFI_LLM_MODEL`
et `AFI_LLM_API_KEY` (service compatible OpenAI), jamais dans le dépôt.

## Déployer en ligne de commande (méthode utilisée)

`vercel deploy` envoie le dossier courant, et la fonction Python embarque tout ce qu'il contient. On déploie
donc depuis une copie qui ne contient que l'application, tirée des fichiers versionnés :

```bash
mkdir -p /chemin/temporaire/afi-agents-ia
git archive HEAD index.py requirements.txt .python-version .vercelignore backend/app backend/data frontend \
  | tar -x -C /chemin/temporaire/afi-agents-ia
cd /chemin/temporaire/afi-agents-ia
npx vercel login          # une fois ; sans compte : « npx vercel --temporary », déploiement à réclamer ensuite
npx vercel deploy --prod
```

La CLI prépare la fonction sur le poste avant l'envoi : elle demande `uv` dans le `PATH`
(`pip install uv`). Sous Windows, elle crée aussi des liens symboliques, ce qui exige le mode développeur de
Windows (Paramètres → Système → Espace développeurs).

**Depuis GitHub (non testé ici).** Sur vercel.com, *Add New… → Project*, importer le dépôt, puis *Deploy*.
Seuls les fichiers versionnés partent, donc aucune donnée réelle, et chaque `git push` sur `main` redéploie.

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
