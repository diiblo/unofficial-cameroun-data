# Manifeste Docker du Gate 2

Versions vérifiées le 22 novembre 2026 sur Docker Desktop, Linux `amd64` : Engine `29.9.3`, Compose `5.7.0`. Les Dockerfiles fixent les images de base par digest ; [uv.lock](../uv.lock) fixe les dépendances Python.

## Images de base

| Usage | Image | Digest vérifié |
| --- | --- | --- |
| Python | `python:3.14.4-slim-bookworm` | `sha256:fc74d22ffd0d5ac395a4b7bdda75a4539758862c49ebf3005647084631e63789` |
| uv | `ghcr.io/astral-sh/uv:0.13.9` | `sha256:d3b601f0c7b118bc1753febf7c41cc80981df678445e0254284eecf84db79a7d` |
| PostgreSQL/PostGIS | `postgis/postgis:17-3.7` | `sha256:d09654ba11d2a091e220e561c32b17ad00b0858045bc29741e7bcedcd9c4ee60` |
| Build Web (Node) | `node:22-alpine` | `sha256:1314fb30ec37592d5845e5a160d522c0e680972aa534549940b8d73bde88481a` |
| Runtime Web (Nginx non-root) | `nginxinc/nginx-unprivileged:1.27-alpine` | `sha256:65e3e85dbaed8ba248841d9d58a899b6197106c23cb0ff1a132b7bfe0547e4c0` |

pgvector est compilé depuis le tag `v0.8.7`, avec vérification du commit `f37c13f68b57d2c3472b2214fbcff699d6d34876`. `OPTFLAGS=""` évite les optimisations natives du processeur de construction. Les paquets Debian de compilation proviennent de dépôts évolutifs : ces choix fixent les bases et le code source, sans garantir une reconstruction binaire identique. La portabilité sur une autre architecture reste à tester.

## Versions observées dans les conteneurs

| Composant | Résultat |
| --- | --- |
| Python | `3.14.4` |
| Backend de construction | `uv_build==0.13.9` |
| Pilote SQL | `psycopg==3.3.9`, `psycopg-binary==3.3.9` |
| Extra notebook | JupyterLab `4.6.6`, Jupyter Server `2.21.1`, ipykernel `7.4.0` ; 96 paquets résolus dans le verrouillage multiplateforme |
| PostgreSQL | `17.12`, paquet `17.12-1.pgdg13+1` |
| Extension PostGIS | `3.7.0` |
| Extension vector | `0.8.7` |
| Ollama depuis `app` | `0.40.16` ; essais réussis pour `qwen2.5:7b` et `qwen3-embedding:4b` ; voir le [manifeste des modèles](02-Ollama.md) |

Les versions SQL sont lues dans le serveur et `pg_extension`. Les requêtes `ST_AsText(ST_SetSRID(ST_MakePoint(9.7,4.0),4326))` et `'[1,0,0]'::vector <=> '[1,0,0]'::vector` retournent respectivement `POINT(9.7 4)` et `0`.

## Images construites localement

Identifiants actualisés le 23 novembre 2026 après l’ajout des corrections canoniques du Gate 8. Ces images ne sont pas publiées dans un registre et leurs tags locaux peuvent changer lors d’une reconstruction.

| Image | Identifiant local |
| --- | --- |
| `telegram-data-app:gate2` | `sha256:5c642e73bf76984ebe3d2b398a9c045b8a6d2016c4d6d15aa16d79a4b7109e3e` |
| `telegram-data-tests:gate2` | `sha256:ed81dd0ef4b5e9b9ad7d007f03676fc2522b856d63054fbf0efaefad0b93f26b` |
| `telegram-data-notebook:gate2` | `sha256:7437f44c5624e8bdda9641cb391e5baa7e7c23acdc733ac62398d6af46c3a983` |
| `telegram-data-db:gate2` | `sha256:809374fff9beb9ae5f8fcc8055b561a5d07f36fd0d26bd2f86630926f3513ca3` |
| `telegram-data-web:v1` | image statique Nginx non-root (`UID 101`, `read_only`, réseau isolé `web_only`) construite depuis [docker/web/Dockerfile](../docker/web/Dockerfile) |

## Contrôles et limites

Actualisation au 2 décembre 2026 : **203 tests unitaires Python** passent dans le conteneur sans réseau (`tests`), **39 tests d’intégration SQL** passent dans `integration-tests`, **4 tests Vitest** + build Vite passent pour `web/`, et `ops security-check` retourne `OK`. Les [migrations](02-Migrations.md) sont embarquées avec le paquet et vérifiées sur des bases temporaires. Le [parcours de revue](08-Matching_Revue.md) et les [corrections canoniques](08-Corrections_Canoniques.md) sont vérifiés jusqu’à l’application atomique des bilans, affectations et révisions, avec concurrence et rollback. La construction vérifie également la commande installée `telegram-data --version`, avant toute copie des tests. L’application fonctionne sous UID 1000 ; aucun fichier `.env`, export source, dossier privé ou environnement Python de l’hôte n’est présent dans son répertoire `/app`.

Les [services worker/Jupyter](02-Services.md) sont vérifiés : précontrôle worker prêt, serveur notebook authentifié publié sur le seul port local, noyau exécuté et dossier persistant après recréation. L’extra Jupyter est installé uniquement dans son image ; le worker partage l’image applicative.

Le volume `telegram-data_postgres_data` est monté sur `/var/lib/postgresql/data`. Une ligne synthétique a été conservée après `docker compose up -d --force-recreate --wait db` ; la table de contrôle a ensuite été supprimée. Le conteneur PostgreSQL reste actif et sain.

Après adoption du modèle 4b, `doctor --check-services --json` confirme PostgreSQL, ses extensions et les deux noms de modèles. Le contrôle distinct `models-smoke` vérifie de vraies inférences synthétiques, mesure 2 560 dimensions et contrôle un aller-retour SQL ; les [résultats et digests Ollama](02-Ollama.md) sont relevés séparément. Aucun téléchargement de modèle ni traitement du corpus n’a été effectué pendant ces vérifications. La qualité métier reste à évaluer.

Références : [uv dans Docker](https://docs.astral.sh/uv/guides/integration/docker/), [images PostGIS](https://github.com/postgis/docker-postgis), [construction de pgvector](https://github.com/pgvector/pgvector), [liste des modèles Ollama](https://docs.ollama.com/api/tags). Le [guide Docker](02-Docker.md) décrit le démarrage.
