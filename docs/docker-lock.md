# Manifeste Docker du Gate 2

Versions vérifiées le 22 novembre 2026 sur Docker Desktop, Linux `amd64` : Engine `29.9.3`, Compose `5.7.0`. Les Dockerfiles fixent les images de base par digest ; [uv.lock](../uv.lock) fixe les dépendances Python.

## Images de base

| Usage | Image | Digest vérifié |
| --- | --- | --- |
| Python | `python:3.14.4-slim-bookworm` | `sha256:fc74d22ffd0d5ac395a4b7bdda75a4539758862c49ebf3005647084631e63789` |
| uv | `ghcr.io/astral-sh/uv:0.13.9` | `sha256:d3b601f0c7b118bc1753febf7c41cc80981df678445e0254284eecf84db79a7d` |
| PostgreSQL/PostGIS | `postgis/postgis:17-3.7` | `sha256:d09654ba11d2a091e220e561c32b17ad00b0858045bc29741e7bcedcd9c4ee60` |

pgvector est compilé depuis le tag `v0.8.7`, avec vérification du commit `f37c13f68b57d2c3472b2214fbcff699d6d34876`. `OPTFLAGS=""` évite les optimisations natives du processeur de construction. Les paquets Debian de compilation proviennent de dépôts évolutifs : ces choix fixent les bases et le code source, sans garantir une reconstruction binaire identique. La portabilité sur une autre architecture reste à tester.

## Versions observées dans les conteneurs

| Composant | Résultat |
| --- | --- |
| Python | `3.14.4` |
| Backend de construction | `uv_build==0.13.9` |
| Pilote SQL | `psycopg==3.3.9`, `psycopg-binary==3.3.9` |
| PostgreSQL | `17.12`, paquet `17.12-1.pgdg13+1` |
| Extension PostGIS | `3.7.0` |
| Extension vector | `0.8.7` |
| Ollama depuis `app` | API accessible ; `qwen2.5:7b` présent ; `qwen3-embedding:0.6b` absent |

Les versions SQL sont lues dans le serveur et `pg_extension`. Les requêtes `ST_AsText(ST_SetSRID(ST_MakePoint(9.7,4.0),4326))` et `'[1,0,0]'::vector <=> '[1,0,0]'::vector` retournent respectivement `POINT(9.7 4)` et `0`.

## Images construites localement

Identifiants relevés après la construction et les tests de cette étape. Ces images ne sont pas publiées dans un registre et leurs tags locaux peuvent changer lors d’une reconstruction.

| Image | Identifiant local |
| --- | --- |
| `telegram-data-app:gate2` | `sha256:c7bcfce313763a652a3e188998fd3787ebbe388fd49a7567a7560e844f03cfb5` |
| `telegram-data-tests:gate2` | `sha256:059feb11df5a786d47d4bade5a89071c84c49912cf87c0384e1fcaaefd859314` |
| `telegram-data-db:gate2` | `sha256:809374fff9beb9ae5f8fcc8055b561a5d07f36fd0d26bd2f86630926f3513ca3` |

## Contrôles et limites

Les 107 tests passent dans le conteneur sans réseau et utilisent le package installé. La construction vérifie également la commande installée `telegram-data --version`, avant toute copie des tests. L’application fonctionne sous UID 1000 ; aucun fichier `.env`, export source, dossier privé ou environnement Python de l’hôte n’est présent dans son répertoire `/app`.

Le volume `telegram-data_postgres_data` est monté sur `/var/lib/postgresql/data`. Une ligne synthétique a été conservée après `docker compose up -d --force-recreate --wait db` ; la table de contrôle a ensuite été supprimée. Le conteneur PostgreSQL reste actif et sain.

`doctor --check-services --json` confirme PostgreSQL et ses extensions (`OK`) et signale le modèle absent (`MODELS_MISSING`), avec code de sortie `1`. Le contrôle des noms par `/api/tags` ne prouve pas l’inférence, la qualité d’extraction ou la dimension des embeddings. Aucun téléchargement de modèle ni traitement du corpus n’a été effectué pendant cette étape. Les versions et digests Ollama ainsi que les appels réels restent à relever.

Références : [uv dans Docker](https://docs.astral.sh/uv/guides/integration/docker/), [images PostGIS](https://github.com/postgis/docker-postgis), [construction de pgvector](https://github.com/pgvector/pgvector), [liste des modèles Ollama](https://docs.ollama.com/api/tags). Le [guide Docker](02-Docker.md) décrit le démarrage.
