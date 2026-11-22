# Services worker et Jupyter du socle

Étape du Gate 2 du 22 novembre 2026. Les services utilisent le package applicatif installé dans Docker. Le précontrôle du worker vérifie son environnement ; Jupyter fournit un espace de diagnostic personnel. Aucun traitement du corpus n’est activé.

## Construire et démarrer

```bash
docker compose build db app tests notebook
docker compose up -d --wait db
docker compose run --rm app migrate apply --json
docker compose run --rm worker
docker compose up -d --wait notebook
```

Les profils `worker` et `analysis` rendent ces services facultatifs ; les commandes qui les nomment les sélectionnent directement. Le démarrage par défaut de Compose conserve uniquement PostgreSQL. Le [guide Docker](02-Docker.md) décrit la configuration des modèles et de la base.

## Précontrôle du worker

`worker` réutilise exactement l’image `telegram-data-app:gate2`, sous UID 1000. Sa commande est `telegram-data worker-check --json`. Elle vérifie PostgreSQL, PostGIS/vector, la présence des deux modèles et la concordance de l’historique de migrations, en lecture seule.

Le résultat est `READY` et le code `0` si tous les contrôles réussissent ; un service absent, une migration en attente ou un historique incohérent donnent `NOT_READY` et le code `1`. Les erreurs de configuration ou d’argument retournent `2`. La CLI accepte `--timeout` entre 0 exclu et 30 secondes incluses, avec 3 secondes par défaut.

Le processus sort après son contrôle. Le rapport indique `mode=PREFLIGHT_ONLY` et `processing_enabled=false` : aucun travail n’est réservé, aucun appel d’inférence n’est lancé et aucune migration n’est appliquée. La boucle durable, les réservations et les tentatives appartiennent au Gate 4.

## Accéder à JupyterLab

Ouvrir `http://127.0.0.1:8888` sur l’hôte Docker Desktop. Pour obtenir l’URL avec le jeton d’accès de la session courante :

```bash
docker compose exec notebook jupyter server list
```

Cette commande affiche le jeton local ; il est aussi utilisable dans le champ de connexion de Jupyter. Le jeton est généré par Jupyter et renouvelé à la recréation du conteneur. Les journaux de démarrage restent au niveau WARN pour conserver l’URL authentifiée hors de ces journaux ; le healthcheck lit le jeton dans le répertoire temporaire du serveur et n’affiche rien.

Le port est publié uniquement sur `127.0.0.1`. `TELEGRAM_DATA_NOTEBOOK_PORT`, documenté dans `.env.example`, permet de choisir un autre port local. L’image conserve l’utilisateur `app` (UID 1000), l’authentification par jeton et le contrôle d’accès aux API. Le service est personnel ; il ne constitue pas un serveur multi-utilisateur.

Le dossier [notebooks](../notebooks) est monté en écriture à `/workspace/notebooks` pour conserver les éditions sur l’hôte. Aucun répertoire privé ni dépôt complet n’est monté. Le fichier `00_diagnostic.ipynb` contient deux cellules de code qui lisent les versions, l’état des migrations et les extensions SQL. Les autres notebooks restent exclus de Git et des builds ; dupliquer le diagnostic pour les essais personnels.

Le diagnostic ouvre ses connexions SQL en lecture seule. Le service utilise encore le rôle d’initialisation du pilote : les rôles applicatifs et leurs droits seront traités au Gate 3. Les bibliothèques analytiques, jeux de données et exports seront intégrés au Gate 9.

Pour arrêter uniquement Jupyter en conservant les fichiers :

```bash
docker compose stop notebook
```

## Dépendances et contrôles

L’extra `notebook` de [pyproject.toml](../pyproject.toml) est verrouillé dans [uv.lock](../uv.lock). Il est installé uniquement dans la cible `notebook` du Dockerfile, à partir du même socle Python. Versions observées : JupyterLab **4.6.6**, Jupyter Server **2.21.1**, ipykernel **7.4.0**, Python **3.14.4**. Le worker et l’image applicative conservent leurs seules dépendances applicatives.

Résultats obtenus dans Docker :

- **127 tests unitaires** réussis sans réseau, dont six nouveaux sur les prérequis worker et l’absence de fuite de jeton du healthcheck.
- **6 tests d’intégration PostgreSQL** réussis ; les migrations et leur historique sont conservés.
- Service worker `READY`, migrations `UP_TO_DATE`, modèles présents, traitement désactivé.
- Jupyter sain ; API sans jeton refusée (`403`), avec jeton acceptée (`200`).
- Deux cellules exécutées avec succès dans un vrai noyau Python ; notebook versionné conservé sans résultats.
- Fichier synthétique conservé après recréation du seul conteneur notebook, puis supprimé après vérification.
- Publication du seul port `127.0.0.1:8888`, UID 1000 et absence de données privées dans le répertoire applicatif confirmés.

Ces preuves complètent le socle du Gate 2. L’évaluation métier reste indépendante et le worker de traitement sera implémenté au Gate 4. Références : [authentification Jupyter](https://jupyter-server.readthedocs.io/en/latest/operators/security.html), [configuration du serveur](https://jupyter-server.readthedocs.io/en/latest/other/full-config.html) et [dépendances optionnelles uv](https://docs.astral.sh/uv/concepts/projects/dependencies/#optional-dependencies).
