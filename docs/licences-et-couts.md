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
| Leaflet | BSD-2 | Carte |
| Fonds OpenStreetMap | ODbL (attribution affichée) | Tuiles de la carte. Pour un trafic élevé, prévoir un serveur de tuiles propre ou un fournisseur, conformément à la politique d'usage d'OSM |

Aucune dépendance n'impose de licence payante.

## Coûts d'exploitation

- **Sans LLM** (configuration par défaut) : coût logiciel nul. Un petit serveur (2 vCPU, 2 à 4 Go de RAM)
  suffit, car les réponses sont calculées en quelques millisecondes.
- **Avec LLM** (`AFI_LLM_PROVIDER=anthropic`) : facturation au nombre de jetons. Le modèle n'est appelé que pour
  les questions **non comprises** par le moteur de règles, et pour la reformulation si elle est activée. Le coût
  dépend donc du taux d'incompréhension, visible dans `GET /api/dalila/statistiques`. Mesurer ce taux pendant
  une phase pilote avant de dimensionner un budget.
- **Voix hébergée** (recommandée en production) : coût de calcul d'un moteur de reconnaissance vocale sur
  serveur, avec un GPU conseillé pour la latence.
