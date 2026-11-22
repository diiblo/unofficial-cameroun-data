"""Serveur personnel, accessible sur le port local publié par Compose."""

c = get_config()
c.ServerApp.ip = "0.0.0.0"
c.ServerApp.port = 8888
c.ServerApp.port_retries = 0
c.ServerApp.open_browser = False
c.ServerApp.root_dir = "/workspace/notebooks"
c.ServerApp.allow_remote_access = False
c.ServerApp.allow_unauthenticated_access = False
# L’authentification par jeton aléatoire de Jupyter reste activée.
# Éviter l’affichage de l’URL contenant le jeton dans les journaux de démarrage.
c.ServerApp.log_level = "WARN"
