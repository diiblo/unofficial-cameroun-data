# Migrations du socle PostgreSQL

Étape du Gate 2 du 22 novembre 2026. La commande `telegram-data migrate` applique les scripts SQL embarqués dans le paquet Python. Elle fonctionne sur un volume existant et sur une base vierge ; elle n’appelle pas Ollama et ne lit aucun fichier Telegram.

## Utilisation dans Docker

```bash
docker compose build app tests
docker compose up -d --wait db
docker compose run --rm app migrate status --json
docker compose run --rm app migrate apply --json
docker compose run --rm app migrate status --json
```

`status` ouvre une transaction en lecture seule. Si aucun historique n’existe, il affiche les scripts en attente sans créer de schéma ni de table. `apply` exécute les migrations manquantes ; une relance conserve les lignes existantes et leurs dates d’application.

| Résultat | Signification |
| --- | --- |
| `PENDING` | Scripts en attente, affichés par `status` ; code `0` si l’historique est cohérent. |
| `APPLIED` | Scripts appliqués et transaction confirmée ; code `0`. |
| `UP_TO_DATE` | Toutes les migrations sont déjà enregistrées ; code `0`. |
| `FAILED` | Historique incompatible, verrou occupé ou erreur SQL ; code `1`. |
| Configuration invalide | `DATABASE_URL` absent/invalide ou argument invalide ; code `2`. |

`--timeout` règle le délai de connexion (5 secondes par défaut, supérieur à 0 et au plus 30). Le moteur fixe un `lock_timeout` de 5 secondes et un `statement_timeout` de 30 secondes. Le verrou applicatif occupé est signalé immédiatement ; relancer après la fin de l’autre exécution. Les messages d’erreur SQL contiennent le nom de migration et le SQLSTATE, sans recopier la requête, les valeurs ni l’URL de connexion.

## Catalogue et historique

Les fichiers se trouvent sous [src/telegram_data/sql_migrations](../src/telegram_data/sql_migrations). Leur nom suit `NNNN_description.sql`, à partir de `0001`, avec des numéros contigus et une description en minuscules. Le [moteur](../src/telegram_data/migrations.py) charge ces ressources depuis le paquet installé, sans montage du dépôt.

Le registre `pipeline.schema_migrations` conserve la version, le nom, l’empreinte SHA-256 des octets SQL, l’horodatage d’application et la version applicative. Le schéma et la table du registre sont initialisés par le moteur dans la même transaction que le premier lot. [.gitattributes](../.gitattributes) impose les fins de ligne LF aux fichiers SQL pour stabiliser ces octets entre les clones Windows et Linux.

L’historique enregistré doit être un préfixe exact du catalogue : une migration appliquée qui a été modifiée, renommée ou retirée, un trou dans l’historique ou une base plus récente que le paquet provoquent un refus. Une correction ajoute une nouvelle migration ; le moteur n’édite pas le registre pour masquer un écart. Aucun retour arrière automatique n’est fourni.

Le statut compare les scripts à l’historique. Il ne constitue pas une comparaison détaillée des objets SQL avec un schéma attendu ; les altérations manuelles des tables restent à contrôler séparément.

## Transaction et première migration

Un verrou consultatif PostgreSQL de transaction, identifié par `int.from_bytes(b"TGRAMMIG", "big")`, protège l’application entre les instances de ce moteur. Tous les scripts en attente et leurs lignes d’historique partagent une transaction. Une erreur annule le lot complet ; les migrations validées lors d’un lot précédent restent en place. Cette gestion suit les [transactions psycopg](https://www.psycopg.org/psycopg3/docs/basic/transactions.html) et les [verrous consultatifs PostgreSQL 17](https://www.postgresql.org/docs/17/explicit-locking.html#ADVISORY-LOCKS).

Les scripts sont du code SQL de confiance, relu et versionné. Ils doivent utiliser des opérations transactionnelles, qualifier les objets par leur schéma et laisser la gestion de transaction au moteur : aucun `BEGIN`, `COMMIT`, `ROLLBACK`, commande psql ou `CREATE INDEX CONCURRENTLY`. Les travaux volumineux seront traités par les jobs, pas par ce lot de migration.

[0001_socle.sql](../src/telegram_data/sql_migrations/0001_socle.sql) vérifie la présence de PostGIS et vector et crée les schémas `raw`, `pipeline`, `staging`, `core`, `audit` et `analytics`. Les extensions déjà installées sont conservées. Les tables RAW, les rôles applicatifs et leurs droits seront ajoutés au Gate 3 ; aucune table métier n’est créée à cette étape.

## Vérifications réelles

```bash
docker compose run --rm tests
docker compose run --rm integration-tests
```

Les tests unitaires restent sans réseau : **121 tests réussis**, dont sept nouveaux sur le catalogue, les ressources embarquées, les empreintes, l’historique et les codes de sortie. Le service distinct `integration-tests` accède à PostgreSQL, crée des bases temporaires uniques à partir de `template0`, puis supprime uniquement celles qu’il a créées. Le rôle de test doit pouvoir créer et supprimer ces bases ; le rôle d’initialisation du pilote le permet.

Les **6 tests d’intégration réussis** contrôlent : statut sans écriture ; installation sur base vierge et relance conservant une donnée sentinelle ; rejet d’une empreinte ou d’un nom modifié ; refus d’un historique inconnu ou incomplet ; annulation d’un lot initial ou incrémental en échec ; refus sous verrou concurrent puis libération du verrou. Les modifications volontaires d’historique de ces tests concernent leurs seules bases jetables.

Dans la base du projet, `0001_socle.sql` est appliquée avec l’empreinte `70579b2247322b84b2700ebab7f889f6c7b86415adf2dbf3811bd2e7123d4ecb`. La relance ne l’applique pas à nouveau. Les six schémas et les extensions PostGIS 3.7.0 et vector 0.8.7 sont présents. Aucune base temporaire de test ne reste après la suite.

Les [services worker/Jupyter](02-Services.md) complètent désormais le socle. Le [suivi](SUIVI_PROGRESSION.md) conserve les travaux restants : migrations métier et ingestion au Gate 3, puis traitement durable au Gate 4.
