# Notebooks du pilote

Le service Docker `notebook` expose JupyterLab sur `http://127.0.0.1:8888`. Voir le [guide des services](../docs/02-Services.md) pour le démarrage et l’accès avec le jeton Jupyter.

`00_diagnostic.ipynb` contient uniquement des contrôles techniques : versions Python et application, état des migrations et extensions PostgreSQL. Il ne lit aucune source Telegram et n’appelle aucun modèle.

Dupliquer ce notebook pour les essais personnels. Les autres notebooks et leurs résultats restent locaux, exclus de Git et des builds Docker. Le dossier courant est monté dans le conteneur pour conserver les éditions après son arrêt. Les jeux privés et l’export Telegram ne sont pas montés ; les analyses et exports seront préparés au Gate 9.
