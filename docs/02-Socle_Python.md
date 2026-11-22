# Socle Python et diagnostic local

Compte rendu de la première étape du 22 novembre 2026, réalisée localement avant l’intégration Docker. Le démarrage courant et les tests passent désormais par les [conteneurs Docker](02-Docker.md). Les résultats ci-dessous décrivent cette première étape ; les dépendances et services actuels figurent dans le [manifeste Docker](docker-lock.md).

## Livrables

- [pyproject.toml](../pyproject.toml) déclare `telegram-data` version `0.1.0`, le package `src/telegram_data` et la commande `telegram-data`.
- [uv.lock](../uv.lock) verrouille le projet actuel. Les versions de construction sont fixées explicitement dans `pyproject.toml`.
- [.python-version](../.python-version) fixe Python `3.14.4`, testé dans l’environnement WSL. La plage admise est `>=3.14,<3.15` ; aucune compatibilité avec d’autres versions n’est déclarée à cette étape.
- [.env.example](../.env.example) documente la connexion PostgreSQL, l’URL Ollama, les modèles, les répertoires, les tailles de lots et l’identité d’opérateur.
- [settings.py](../src/telegram_data/settings.py) valide la configuration d’environnement sans créer de répertoire ni ouvrir les données.
- [cli.py](../src/telegram_data/cli.py) fournit un diagnostic local en texte ou JSON.

Le socle utilise seulement la bibliothèque standard à l’exécution. Le moteur de construction est `uv_build==0.13.9` ; uv `0.13.9` a été utilisé pour le verrouillage, la synchronisation et les archives. Les pilotes SQL, contrats Pydantic, traitements analytiques et clients de modèles seront déclarés et verrouillés lorsqu’ils seront intégrés.

Le choix du format `src/` et du moteur de construction suit la [documentation officielle du backend uv](https://docs.astral.sh/uv/concepts/build-backend/). Les commandes de verrouillage et d’installation suivent le [guide des projets uv](https://docs.astral.sh/uv/guides/projects/).

## Démarrage local du socle

Prérequis pour reconstruire l’environnement : Python `3.14.4` et uv, selon les [instructions d’installation officielles](https://docs.astral.sh/uv/getting-started/installation/). Pendant cette étape, uv a été installé dans un répertoire temporaire pour éviter toute modification du Python système ; la `.venv` du projet reste utilisable directement.

```bash
uv sync --locked
uv run --locked telegram-data --version
uv run --locked telegram-data doctor
uv run --locked telegram-data doctor --json
uv run --locked python -m unittest discover -s tests/unit -p 'test_*.py' -v
```

Dans l’environnement déjà préparé :

```bash
.venv/bin/telegram-data doctor
.venv/bin/python -m telegram_data --version
```

Le diagnostic ne charge pas automatiquement de fichier `.env`. Les variables doivent être présentes dans l’environnement, ou chargées explicitement par uv :

```bash
uv run --locked --env-file .env.example telegram-data doctor --json
```

Le mot de passe de `.env.example` est un exemple à remplacer avant toute vraie connexion. Les fichiers `.env` locaux restent exclus de Git. Les répertoires de données sont relatifs au répertoire courant, sauf si des chemins absolus sont configurés. Le diagnostic ne les crée pas et ne lit ni les sources Telegram ni le lot réservé à l’évaluation.

L’URL pilote `http://host.docker.internal:11434` correspond à l’architecture Docker Desktop prévue. Pour une exécution directe sous WSL, l’adresse d’accès à Ollama devra être adaptée et vérifiée lors de l’intégration des services.

## Portée du diagnostic

Un code de sortie `0` indique une configuration locale valide. Le JSON annonce explicitement `services_checked=false`, `database_status=NOT_CHECKED` et `ollama_status=NOT_CHECKED` ; une URL configurée ne prouve pas qu’un service répond. Une configuration invalide retourne le code `2`, avec le nom de la variable concernée et sans recopier le secret de connexion.

Le diagnostic indique seulement si la base et l’opérateur sont configurés ; il n’affiche pas l’URL PostgreSQL, son mot de passe ni l’identité d’opérateur. Les URL Ollama contenant des identifiants, une requête ou un fragment sont refusées. Les tailles de lots et la concurrence doivent être des entiers positifs. Les modèles pilotes restent `qwen2.5:7b` et `qwen3-embedding:0.6b`, avec un lot de 20 et une concurrence de 1.

## Vérifications réalisées

- 99 tests réussis : les 87 contrôles précédents et 12 contrôles de configuration et CLI.
- Verrouillage vérifié et synchronisation réussie avec Python `3.14.4` et uv `0.13.9`.
- Construction du paquet source et d’une wheel avec `uv build`, puis installation de la wheel dans un environnement vierge temporaire.
- Exécution de `telegram-data doctor --json` et `python -m telegram_data --version` depuis `/tmp`, hors du dépôt, avec concordance de la version installée.
- Contenu des deux archives inspecté : aucun export Telegram, dossier privé, sauvegarde ou fichier `.env` inclus.
- Diagnostic testé sans connexion réseau ni lecture des fichiers de données ; erreurs et représentations de configuration contrôlées contre les fuites du mot de passe de test.

La base de données, les images Docker et leurs digests, les extensions SQL et les appels Ollama ne sont pas déclarés opérationnels. La prochaine étape du Gate 2 porte sur ces services et leur configuration reproductible.
