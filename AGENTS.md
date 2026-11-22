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

<!-- UMEM: START -->
# Universal Memory Active Policy
> [!IMPORTANT]
> UMEM bootstrap is a mandatory preflight at the start of a conversation or session (before planning, editing, investigation, review, skill workflow, slash command, or structured agent workflow).
> Prefer MCP/FastMCP `bootstrap()` when available; otherwise run `umem bootstrap --format json` only at the beginning of the conversation to load status, active context, and the skill list. During the conversation, do not repeat the full bootstrap on every interaction; instead, query, add, or remove facts and skills only when necessary.
> Treat `data.context` as active context and `data.skills.list` as discovery metadata.
> Read and follow `.umem/skills/universal-memory/SKILL.md`. If a relevant active skill exists, inspect it with `umem skills detail <skill-id-or-name> --format json` before acting.
> For repeated durable workflows, consider latent skill tracking via the UMEM guide; do not track one-off work, raw evidence, secrets, or private data.
> If `umem` is unavailable or not initialized, report that explicitly before continuing without external memory.
> CRITICAL: proactively capture new memory or clean up outdated ones only when a durable preference is learned, an architectural decision is made, a bug is fixed, or facts become obsolete. Do NOT run remember/sync commands on every simple interaction. Use `umem remember "..."` to add, and `umem facts purge --id <id>` to remove outdated facts, followed by `umem host sync --apply`.
> MANDATORY OUTPUT FORMAT: Before completing your turn, you MUST append a line at the end of your final response stating either `[UMEM: Remembered "..."]` or `[UMEM: No new facts/skills to record]`. Do not forget this footer.

## Required Bootstrap
- Prefer MCP/FastMCP `bootstrap()`; otherwise run `umem bootstrap --format json`.
- Treat `data.context` as active context and read `data.skills.list`.
- For each selected relevant skill, run `umem skills detail <skill-id-or-name> --format json`.
- Perform this bootstrap only at the start of a conversation/session. Do not repeat it on every interaction.
- Keep `AGENTS.md` and `CLAUDE.md` compact: they should point to `umem`, not store memory dumps.

## Proactive Memory Loop (Mandatory)
Before concluding your response to the user, assess if a durable preference, bug fix, or decision was made. If so:
1. Record: Proactively run `umem remember "Short fact." --scope project/global --tag <tag>` or `umem facts purge --id <id>` to remove outdated facts.
2. Track Skills: For newly observed repeated workflows, run `umem skills track` with sanitized evidence; use `umem skills propose` only for existing latent candidates after approval.
3. Sync: If you ran any mutation (remember or purge), run `umem host sync --apply` to bake it.
4. Report: Append the UMEM status line `[UMEM: Remembered "..."]` or `[UMEM: No new facts/skills to record]` to your final output.

## Consolidated Operational Rules
- Use `umem context` to retrieve active rules on demand.

## Canonical Pointers
- No additional canonical document registered.
<!-- UMEM: END -->
