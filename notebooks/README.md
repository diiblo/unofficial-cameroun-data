# Notebooks du pilote

Le service Docker `notebook` expose JupyterLab sur `http://127.0.0.1:8888`. Voir le [guide des services](../docs/02-Services.md) pour le démarrage et l’accès avec le jeton Jupyter.

`00_diagnostic.ipynb` contient uniquement des contrôles techniques en lecture seule : versions Python et application, état des migrations, extensions PostgreSQL et consultation de `analytics.volume_reconciliation`. Il ne lit aucune source Telegram brute et n’appelle aucun modèle.

Dupliquer ce notebook pour les essais personnels et l’exploration des vues `analytics.*` ou des exports Parquet/CSV. Les autres notebooks et leurs résultats restent locaux, exclus de Git et des builds Docker. Le dossier courant est monté dans le conteneur pour conserver les éditions après son arrêt. Les jeux privés et l’export Telegram ne sont pas montés ; voir la [fiche analytique et exports](../docs/09-Analytique_BI.md).
