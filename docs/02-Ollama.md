# Vérification des modèles locaux dans Docker

Étape du Gate 2 du 22 novembre 2026. L’utilisateur retient `qwen3-embedding:4b`, déjà installé sur l’hôte, à la place du candidat 0.6b ([ADR 0002](adr/0002-modele-embeddings-4b.md)). Aucun téléchargement de poids n’est nécessaire pour cette étape.

## Reproduire les contrôles

```bash
docker compose build app tests
docker compose run --rm tests
docker compose run --rm app doctor --check-services --json
docker compose run --rm app models-smoke --json --timeout 180
```

`doctor` vérifie la présence des modèles ; `models-smoke` réalise les inférences. La commande utilise uniquement des textes synthétiques intégrés au code, sans argument permettant de charger le corpus ou la réserve d’évaluation. Les appels sont séquentiels, avec température 0 et graine 42 pour l’extraction ; `keep_alive=0` libère chaque modèle après son appel. Le délai réseau est de 120 secondes par appel par défaut, configurable entre 0 exclu et 300 secondes incluses. Un échec retourne `1`, avec un message technique sans réponse brute ni secret SQL ; un argument ou une configuration invalide retourne `2`.

## Manifeste des modèles observés

Ollama `0.40.16` répond depuis le service Docker `app` à l’adresse configurée `http://host.docker.internal:11434`.

| Usage | Modèle | Quantification | Digest SHA-256 observé |
| --- | --- | --- | --- |
| Extraction | `qwen2.5:7b` | `Q4_K_M` | `845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e` |
| Embeddings | `qwen3-embedding:4b` | `Q4_K_M` | `df5bd2e3c74cd8d069d21dc038f1b359fcdc9458fce1c99bd43c9eb1518ff907` |

Les digests sont lus dans `/api/tags` avant et après les essais et doivent rester identiques. Le rapport sélectionne uniquement les modèles configurés, sans chemins locaux de poids ni métadonnées d’autres modèles. Ces valeurs sont un relevé vérifié ; le verrouillage d’un espace vectoriel lors des traitements appartient au Gate 7.

## Essais techniques

La recette `gate2-models-v1`, dans [model_smoke.py](../src/telegram_data/model_smoke.py), comporte :

1. Trois appels structurés à `/api/generate` : salutation sans incident, incendie unique, puis incendie et inondation distincts. La réponse attendue est le mini-contrat `{"event_count": 0}`, `1` ou `2`. Les clés, le type entier et la fin de génération sont vérifiés. Ce mini-contrat ne remplace pas le futur schéma d’extraction métier.
2. Un appel groupé à `/api/embed` sur trois textes, dont deux identiques. `truncate=false` interdit une troncature silencieuse ; aucun paramètre `dimensions` n’est envoyé. Les sorties doivent être numériques, finies, non nulles et de même dimension ; la similarité cosinus des deux entrées identiques doit être proche de 1.
3. Un aller-retour du premier vecteur dans une table PostgreSQL temporaire : dimension et distance cosinus à soi-même contrôlées. La transaction ferme et supprime la table ; aucun texte ou vecteur du test ne reste dans une table métier. Aucun appel Ollama n’est effectué sous transaction SQL ouverte.

Le contrôle réel du 22 novembre à 22:02:31 UTC retourne `status=OK` et le code `0`. Les trois cas structurés prennent environ 10,3 secondes chacun ; le lot d’embeddings prend 5,7 secondes. Ces durées incluent les chargements avec `keep_alive=0` et ne constituent pas un benchmark de débit.

La dimension observée est **2 560**. Les normes sont comprises entre 0,99999997 et 1,00000050 ; le cosinus des deux entrées identiques vaut 1. Le stockage et la distance exacte fonctionnent avec `vector`, avec une distance à soi-même de 0 après stockage SQL. Le rapport n’affiche pas les vecteurs. La contrainte d’indexation des vecteurs de plus de 2 000 dimensions est documentée dans l’ADR 0002 ; la recherche exacte prévue pour le pilote reste applicable.

Les 114 tests unitaires passent dans Docker sans réseau, dont sept nouveaux tests sur les erreurs de protocole, digests, sorties structurées, vecteurs et cycle SQL temporaire.

Ces contrôles ne mesurent pas le rappel, la qualité des rapprochements, le débit ni les performances à chaud. Le rapport annonce `quality_gate_validated=false`. Aucun message Telegram ni candidat réservé au jeu final n’est utilisé.

## Suite du Gate 2

Le [mécanisme de migrations](02-Migrations.md) est désormais disponible. Les services worker/Jupyter prévus par le [plan global](PLAN_PROGRESSION.md) restent à préparer avant la clôture du socle. Les validations métier et partitions du Gate 1 restent également ouvertes.

Références d’API : [génération structurée](https://docs.ollama.com/api/generate), [embeddings](https://docs.ollama.com/api/embed) et [modèle 4b](https://ollama.com/library/qwen3-embedding:4b). Le [guide Docker](02-Docker.md) décrit les services et la configuration.
