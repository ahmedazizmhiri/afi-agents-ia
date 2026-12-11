# Dépendances, licences et coûts

## Dépendances

| Composant | Licence | Usage |
|---|---|---|
| FastAPI, Starlette, Pydantic, Uvicorn | MIT / BSD | API HTTP |
| SQLAlchemy, PyMySQL | MIT | Accès à SQLite et à MariaDB |
| PyYAML | MIT | Règles et configuration |
| rdflib, owlrl | BSD / W3C | Ontologie RDF/OWL, SPARQL, raisonnement OWL RL |
| fpdf2 | LGPL-3.0 | Rapports PDF |
| uharfbuzz | Apache-2.0 | Mise en forme de l'arabe dans les PDF |
| pypdf | BSD | Lecture des sources PDF |
| PyJWT | MIT | Vérification des jetons d'identité du SSO |
| cryptography | Apache-2.0 / BSD | Clés du SSO, chiffrement des sauvegardes |
| anthropic (optionnel) | MIT | Client du LLM, désactivé par défaut |
| faster-whisper, CTranslate2 (voix hébergée, optionnel) | MIT | Dictée sur le serveur |
| Modèles Whisper (OpenAI, conversion CTranslate2) | MIT | Poids du modèle de dictée |
| PyAV (voix hébergée, optionnel) | BSD-3-Clause | Décodage des enregistrements. Les roues incluent FFmpeg sous LGPL-3.0 ou ultérieure, ainsi que des bibliothèques vidéo sous GPL (x264, x265), inutilisées ici |
| numpy, onnxruntime (voix hébergée, optionnel) | BSD-3-Clause, MIT | Calcul |
| piper-tts (voix hébergée, optionnel) | GPL-3.0 ou ultérieure, avec espeak-ng (GPL-3.0) | Lecture sur le serveur |
| Voix Piper par défaut | `fr_FR-siwis`, `ar_JO-clartts` : CC BY 4.0 ; `en_US-ljspeech` : domaine public ; `de_DE-thorsten` : CC0 | Licence des données d'entraînement, selon la fiche MODEL_CARD de chaque voix |
| Leaflet | BSD-2 | Carte |
| Three.js (copie locale dans `frontend/vendor/three`) | MIT | Mascotte 3D de Dalila (WebGL) |
| Logo de l'AFI (`frontend/img`) | Propriété de l'AFI | Fourni par l'AFI pour ce prototype ; à ne pas réutiliser hors de ses services |
| Fonds OpenStreetMap | ODbL (attribution affichée) | Tuiles de la carte. Pour un trafic élevé, prévoir un serveur de tuiles propre ou un fournisseur, conformément à la politique d'usage d'OSM |

Aucune dépendance n'impose de licence payante.

**Voix hébergée.** Piper est sous GPL-3.0, une licence qui ne couvre pas l'usage en réseau (contrairement à
l'AGPL). Utilisé sur le serveur de l'AFI, il ne crée donc pas d'obligation de publier du code. Les obligations de
la GPL s'appliqueraient si l'AFI distribuait à des tiers un ensemble logiciel incluant Piper.

Les voix CC BY 4.0 demandent de citer leur source, par exemple sur la page de confidentialité ou dans les
mentions légales :

- `siwis` : SIWIS French Speech Synthesis Database ;
- `clartts` : ClArTTS.

Plusieurs voix du catalogue Piper sont exclues par défaut :

- `en_GB-alan` : « tous droits réservés », non autorisée pour un usage commercial ;
- `tr_TR-dfki` et `en_US-hfc_female` : CC BY-NC-SA 4.0, non commerciales ;
- `ar_JO-kareem` : aucune licence indiquée.

Ces points sont à valider par le juriste de l'AFI avant la mise en service.

## Coûts d'exploitation

- **Sans LLM** (configuration par défaut) : coût logiciel nul. Un petit serveur (2 vCPU, 2 à 4 Go de RAM)
  suffit, car les réponses sont calculées en quelques millisecondes.
- **Agent IA sur modèle local** (`AFI_LLM_PROVIDER=ollama`, recommandé) : coût logiciel nul. Ollama est sous
  licence MIT et Qwen3 4B Instruct sous licence Apache 2.0 (usage commercial permis). Le modèle occupe 2,5 Go
  sur disque. Il lui faut environ 3,5 Go de mémoire, de préférence sur un GPU : 10 à 20 s par question à
  plusieurs volets avec un GPU de 4 Go partagé avec le processeur. Un GPU de 8 Go ou plus garde tout le modèle
  en mémoire vidéo et réduit ce délai. Aucune donnée ne quitte le serveur.
- **Agent IA sur un service compatible OpenAI** (`AFI_LLM_PROVIDER=openai`) : selon l'offre du fournisseur.
  Les offres gratuites (Groq, Google Gemini, OpenRouter…) imposent des quotas et peuvent utiliser les données
  envoyées. Elles conviennent pour une démonstration sur des données fictives, pas pour la production.
- **Avec LLM Anthropic** (`AFI_LLM_PROVIDER=anthropic`) : facturation au nombre de jetons. Le modèle n'est appelé que pour
  les questions **non comprises** par le moteur de règles, et pour la reformulation si elle est activée. Le coût
  dépend donc du taux d'incompréhension, visible dans `GET /api/dalila/statistiques`. Mesurer ce taux pendant
  une phase pilote avant de dimensionner un budget.
- **Voix hébergée** (`AFI_VOICE_MODE=heberge`, recommandée en production) : aucun coût à l'usage, et le
  processeur suffit, sans GPU. Avec le modèle `small`, une dictée de 4 à 7 s prend 2 à 3 s sur un processeur à
  16 fils d'exécution. Il faut compter environ 1 Go de mémoire par worker uvicorn, plus 160 Mo par voix au-delà
  de deux. Les modèles occupent 0,7 Go sur disque. Détails et mesures :
  [exploitation.md](exploitation.md#5-voix-hébergée-de-dalila-facultatif).
