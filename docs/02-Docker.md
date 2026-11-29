# Exécution dans Docker

Étape du Gate 2 du 22 novembre 2026. Docker contient le Python applicatif, son pilote SQL, les tests et PostgreSQL. Ollama reste un service de l’hôte. Aucune installation Python sur l’hôte n’est nécessaire pour les commandes suivantes.

## Configuration et démarrage

Depuis la racine du dépôt, créer `.env` seulement s’il n’existe pas :

```bash
test -e .env || cp .env.example .env
```

Dans un nouvel environnement, remplacer `change-me` dans `POSTGRES_PASSWORD` et `DATABASE_URL` par le même mot de passe ; les caractères spéciaux d’une URL doivent être encodés. Un secret aléatoire local a déjà été préparé pour l’environnement de développement actuel. `.env` est exclu de Git et des builds. Compose transmet explicitement les variables utiles aux services ; le programme Python ne charge pas lui-même `.env`.

```bash
docker compose config --quiet
docker compose build db app tests notebook
docker compose run --rm tests
docker compose up -d --wait db
docker compose run --rm app migrate apply --json
docker compose run --rm app doctor --json
docker compose run --rm app doctor --check-services --json
docker compose run --rm app models-smoke --json --timeout 180
docker compose run --rm worker
docker compose up -d --wait notebook
```

Le service `app` utilise le profil `tools` et `tests` le profil `test`. Les commandes `run` et `build` qui les nomment les sélectionnent explicitement. Un simple `docker compose up -d` lance seulement la base. Les [profils Compose](https://docs.docker.com/compose/how-tos/profiles/) évitent de lancer la suite de tests à chaque démarrage.

## Services et données

- [Dockerfile](../Dockerfile) : Python 3.14.4, installation figée par `uv sync --locked`, paquet installé sans mode editable, exécution sous l’utilisateur `app` (UID 1000). Les outils de construction restent dans leurs étapes dédiées.
- [compose.yaml](../compose.yaml) : PostgreSQL possède un healthcheck ; `app` attend une base saine. Aucun port PostgreSQL n’est publié sur l’hôte. Le conteneur de tests utilise `network_mode: none`.
- [Image PostgreSQL](../docker/postgres/Dockerfile) : PostGIS fourni par l’image officielle ; pgvector compilé depuis un commit vérifié, sans optimisation liée au processeur de construction. Les compilateurs ne sont pas copiés dans l’image finale.
- [Initialisation SQL](../docker/postgres/20-extensions.sql) : activation de PostGIS et vector lors de la création d’une base vierge. Ces scripts ne sont pas rejoués pour un volume déjà initialisé. La commande [migrate](02-Migrations.md) gère séparément les évolutions versionnées sur les volumes existants.
- Le volume nommé `telegram-data_postgres_data` conserve la base lors de l’arrêt des conteneurs. `docker compose down` le conserve également ; l’option `--volumes` le supprimerait. Le rôle `telegram` est le rôle d’initialisation du pilote ; les rôles applicatifs et migrations métier seront traités au Gate 3.
- Les services applicatifs et les tests ne montent aucun répertoire privé. Le contexte Docker exclut les exports, secrets, sauvegardes, la `.venv` et la documentation contenant l’export source.

Le service `integration-tests` (profil `test`) utilise l’image de tests et le réseau PostgreSQL. `docker compose run --rm integration-tests` vérifie les migrations sur des bases temporaires distinctes de la base applicative ; le service `tests` conserve son réseau désactivé.

Le [guide des services](02-Services.md) décrit `worker` (profil `worker`, contrôle ponctuel sans traitement) et `notebook` (profil `analysis`, JupyterLab local avec authentification). Jupyter possède une image dédiée avec l’extra `notebook` ; l’application et le worker partagent l’image légère. Le dossier `notebooks/` est le seul montage applicatif ajouté, persistant sur l’hôte et sans source Telegram.

Pour consulter la base sans publier de port :

```bash
docker compose exec db psql -U telegram -d telegram_data
```

Modifier le mot de passe dans `.env` ne modifie pas celui d’un rôle déjà créé dans le volume ; une rotation doit aussi être appliquée dans PostgreSQL.

## Diagnostic des services

`doctor` seul conserve son diagnostic sans appel réseau. `doctor --check-services` effectue deux contrôles en lecture seule : connexion PostgreSQL et présence des extensions ; `GET /api/tags` sur Ollama et présence exacte des deux noms de modèles configurés. Il ne lit aucun message Telegram, ne lance aucune inférence et ne télécharge aucun modèle.

Le délai de connexion est configurable par `--timeout` (3 secondes par défaut, supérieur à 0 et au plus 30). Les requêtes SQL ont un `statement_timeout` de 5 secondes et la réponse Ollama est limitée à 1 Mio. Le rapport ne contient ni URL SQL, ni mot de passe, ni liste des modèles sans rapport avec la configuration.

| Code | Signification |
| --- | --- |
| `0` | Configuration valide ; avec `--check-services`, tous les contrôles sont `OK`. |
| `1` | Service inaccessible, extension absente, réponse Ollama invalide ou modèle manquant. |
| `2` | Configuration ou argument invalide. |

L’adresse par défaut est `http://host.docker.internal:11434`. L’accès depuis le conteneur doit être vérifié même si Ollama répond sur l’hôte ; la configuration d’écoute et le pare-feu de l’hôte peuvent intervenir. Les résultats mesurés figurent dans le [manifeste](docker-lock.md) et le [suivi](SUIVI_PROGRESSION.md).

## Portabilité Fedora et Kiri

Le service facultatif `calibration` utilise l’image de tests, le réseau hôte et un montage limité à `data/private/` pour joindre Ollama sur `127.0.0.1:11434` pendant les évaluations hors base. Il ne publie aucun port et ne démarre qu’avec `docker compose run --rm calibration`. Voir la [procédure du Gate 8](08-Evaluation_Matching.md).

Pour une commande applicative ponctuelle sur Fedora, [compose.ollama-local.yaml](../compose.ollama-local.yaml) place seulement `app` sur le réseau hôte. [run_app_local.py](../scripts/run_app_local.py) vérifie la base saine du projet, résout son adresse sur le réseau Docker à chaque lancement et remplace l’hôte `db` dans `DATABASE_URL` sans afficher les identifiants. Le service Ollama reste joignable sur sa boucle locale, la base reste sans port publié et le conteneur temporaire est supprimé à la fin. Le montage en écriture se limite à `data/private/`. Lancer depuis le dépôt après avoir démarré `db` :

```bash
DOCKER_HOST=unix:///run/kiri/docker.sock python scripts/run_app_local.py doctor --check-services --json
```

Ce chemin est facultatif : le service `app` ordinaire et le worker restent sur le réseau Compose. Le diagnostic local du 29 novembre vérifie PostgreSQL, PostGIS, pgvector, Ollama et les deux modèles (`OK`) ; l’identité d’opérateur n’est pas encore configurée. Aucun paramètre réseau de Fedora ou d’Ollama n’est modifié.

Sur Fedora, le contexte Docker `kiri` répond aux commandes Compose. Le 28 novembre 2026, les modèles Ollama configurés sont présents sur l’hôte, mais Ollama écoute uniquement sur `127.0.0.1:11434`. Dans Compose, `host.docker.internal` désigne la passerelle de l’hôte (`host-gateway`) : une écoute limitée à la boucle locale ne prouve donc pas que le conteneur ordinaire peut joindre Ollama. Les images ont ensuite été construites et les diagnostics conteneurisés sont consignés dans le [suivi](SUIVI_PROGRESSION.md).

Les contrôles préalables ci-dessous sont en lecture seule et ne modifient ni le moteur Docker ni Ollama :

```bash
docker context show
docker compose config --quiet
docker compose ps --all
ollama list
ss -ltn '( sport = :11434 )'
```

Après construction des images du projet, `docker compose run --rm app doctor --check-services --json` distinguera une base indisponible, un modèle absent et une liaison Ollama inaccessible. Garder les changements de configuration nécessaires dans ce projet et vérifier leur portée avant de lancer les services.

Les modèles pilotes actuels sont `qwen2.5:7b` et `qwen3-embedding:4b`. La commande distincte `models-smoke` lance des inférences synthétiques et un contrôle pgvector ; ses résultats, limites et digests sont décrits dans la [fiche Ollama](02-Ollama.md).

## Dépendances

Les images de base sont référencées par digest dans les Dockerfiles. [uv.lock](../uv.lock) verrouille les dépendances Python, dont `psycopg[binary]`. Pour mettre à jour ce fichier, utiliser l’étape `toolchain` dans Docker :

```bash
docker build --target toolchain -t telegram-data-toolchain:gate2 .
docker run --rm --user "$(id -u):$(id -g)" \
  --mount "type=bind,source=$PWD,target=/workspace" --workdir /workspace \
  --env UV_CACHE_DIR=/tmp/uv-cache --env UV_PYTHON_DOWNLOADS=never \
  --entrypoint uv telegram-data-toolchain:gate2 lock --python /usr/local/bin/python
```

Ce montage sert uniquement à modifier le verrouillage du dépôt ; les commandes applicatives habituelles n’en ont pas besoin. La construction suit le [guide Docker de uv](https://docs.astral.sh/uv/guides/integration/docker/). Le choix de la base suit les versions maintenues de [docker-postgis](https://github.com/postgis/docker-postgis), et la compilation suit les instructions de [pgvector](https://github.com/pgvector/pgvector).
