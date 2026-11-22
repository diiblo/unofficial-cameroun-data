# ADR 0002 Modèle pilote d’embeddings 4b

Date : 22 novembre 2026. Statut : retenu à la demande de l’utilisateur. Cette décision actualise le candidat d’embeddings de l’[ADR 0001](0001-architecture-v1.md).

L’utilisateur a installé `qwen3-embedding:4b` et autorise son utilisation pour le pilote. Il remplace `qwen3-embedding:0.6b` dans les valeurs par défaut Python, Compose et `.env.example`. La configuration locale `.env` est alignée ; une variable d’environnement explicite garde priorité. Le modèle d’extraction reste `qwen2.5:7b`.

La sortie native mesurée dans les [essais Docker](../02-Ollama.md) possède 2 560 dimensions, sans paramètre de réduction. La dimension n’est pas déduite du nom du modèle et n’est pas figée dans le client. Un modèle, un digest ou une recette différents définissent un autre espace : leurs vecteurs ne devront pas être mélangés au Gate 7.

Le stockage `vector` et la recherche exacte acceptent cette dimension. Les index HNSW et IVFFlat sur `vector` sont limités à 2 000 dimensions selon la [documentation pgvector](https://github.com/pgvector/pgvector#hnsw) ; `halfvec` accepte jusqu’à 4 000 dimensions pour ces index. Le pilote conserve la recherche exacte prévue par l’ADR 0001. Une éventuelle indexation ou réduction de dimension fera l’objet d’une mesure de rappel et d’une recette distincte ; aucun index incompatible n’est créé pendant cette étape.

Les essais du Gate 2 prouvent l’accès et le fonctionnement technique. Ils ne valident ni la qualité de recherche, ni les seuils de rapprochement, ni la tenue en charge, à évaluer aux Gates 5 et 7. Les poids restent dans Ollama sur l’hôte et les digests observés sont consignés dans le [manifeste](../02-Ollama.md).
