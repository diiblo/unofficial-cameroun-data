# Consignes de travail pour Telegram Data

## Commits et suivi

- Créer un commit local à chaque étape cohérente terminée et vérifiée, conformément à la demande de l’utilisateur.
- Nommer les commits selon `type(scope): description`, avec une description précise en français. Exemples : `docs(gate0): cadrer la V1`, `feat(gate1): profiler les exports Telegram`, `fix(gate1): proteger les annotations existantes`.
- Utiliser les types `feat`, `fix`, `docs`, `test`, `chore` ou `refactor` et un périmètre explicite, comme `gate1` ou `repo`.
- Mettre à jour `docs/CHECKLIST.md` et `docs/SUIVI_PROGRESSION.md` avec les résultats de l’étape, dans le même commit lorsque ces fichiers sont concernés.
- Exécuter les contrôles adaptés au changement avant de commiter. Une modification documentaire seule nécessite une vérification de son contenu et de ses liens.
- Sélectionner explicitement les fichiers à indexer et inspecter le contenu indexé avant le commit. Préserver les modifications sans rapport avec l’étape.
- Conserver l’historique existant et effectuer les corrections par de nouveaux commits.
- Les commits sont locaux ; une publication distante nécessite une demande de l’utilisateur.

## Données du projet

- Ne jamais indexer `result.json`, les répertoires `data/input/`, `data/output/`, `data/private/`, les sauvegardes ou les secrets.
- Les annotations proposées par une IA restent des brouillons jusqu’à une revue humaine effective ; un commit ne constitue pas une validation métier ou un passage de Gate.
- La lecture de `docs/result.json` est autorisée pour les travaux du Gate 1 depuis le 20 novembre 2026.
