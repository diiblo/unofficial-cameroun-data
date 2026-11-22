# Jeu initial de rapprochement du Gate 1

Date : 20 novembre 2026. État : sélection exploratoire de 30 paires, labels IA proposés et contrôlés techniquement. Aucune validation humaine, partition finale ou mesure de qualité du matching n’est acquise.

Cette fiche décrit la sélection initiale. La [revue du 22 novembre](01-Revue_Humaine.md) enregistre désormais trois paires validées dans une version distincte, dont une décision d’actualisation après capture du suspect. Les sections suivantes conservent les propositions initiales pour comparaison.

## Objectif et sélection

Préparer un jeu distinct de comparaisons pour évaluer la recherche de faits voisins et les décisions de rapprochement. La sélection porte sur des publications de l’export réel, au-delà des 100 messages du premier échantillon d’extraction. Elle n’est pas dérivée du score des 30 pistes lexicales initiales : celles-ci restent inchangées et sans label.

Chaque comparaison désigne deux publications et un passage cible dans chacune. Cette précision est nécessaire lorsqu’un texte décrit plusieurs faits : le meurtre d’une personne et la capture ultérieure du suspect peuvent être liés tout en restant deux événements distincts.

| Label proposé | Paires | Cas représentés |
| --- | --- | --- |
| `SAME_EVENT` | 8 | Témoignage découpé en plusieurs publications, nouvelle mention d’un accident ou d’une attaque, victime comprise dans un bilan déjà annoncé. |
| `UPDATE` | 10 | Bilans humains révisés ou nouvellement chiffrés, identification rapportée, rectification explicite d’une personne interpellée. |
| `DISTINCT_EVENT` | 8 | Accidents de bus le même jour, nouvelle occurrence au même endroit, récits similaires de victimes distinctes, homicide et capture liés mais distincts. |
| `UNCERTAIN` | 4 | Lieux contradictoires, prénom seul, personne disparue et corps non identifié. |

Les 30 paires utilisent **47 publications distinctes** ; 9 appartiennent aussi à l’échantillon initial d’extraction. Le caractère distinct du jeu tient à sa tâche de comparaison et à sa sélection élargie, pas à une absence totale de sources communes. Il faudra tenir compte de ces recouvrements pour construire les partitions globales.

Ce petit jeu est un point de départ volontairement centré sur des cas difficiles. Sa répartition ne représente ni la fréquence des doublons dans l’historique ni une taille suffisante pour calibrer et garantir une automatisation sûre.

## Cas utiles à la revue

- Une attaque est annoncée à sept morts, puis huit après le décès d’un blessé : conserver les deux observations, sans addition à quinze. Les totaux cumulés de guerre figurant dans les mêmes textes ne sont pas le bilan de cette attaque.
- Un bilan approximatif ou minimal reste identifié comme tel. « Environ 19 » et « au moins 1 » ne sont pas transformés en valeurs exactes par le jeu de paires.
- Un texte annonce deux personnes écrasées, le suivant trois morts : ce n’est pas une preuve d’un bilan de décès passant de deux à trois. Le statut initial des deux personnes n’était pas précisé.
- Deux accidents de bus surviennent le même jour sur des trajets différents. Le second texte indique expressément qu’il s’agit d’un autre drame.
- Un récit scolaire rapporte un homicide, puis un autre texte mentionne cet homicide et la capture du suspect. Une paire compare les deux mentions du meurtre ; une autre compare le meurtre à la capture. Les mêmes identifiants de publication ne suffisent pas à définir une paire d’événements.
- Une correction explicite d’identité soutient une proposition d’actualisation, tout en imposant une revue. Les accusations et les affirmations de culpabilité restent attribuées aux sources.

Les quatre cas incertains sont `match-027` à `match-030`. Ils couvrent des localités différentes pour des récits proches, un prénom commun sans identification suffisante, une possible erreur de nom de lieu et l’identité non confirmée d’un corps. Les informations publiées plus tard ne servent pas à masquer l’incertitude présente dans les deux sources comparées.

## Livrables locaux

Les fichiers contenant des textes, noms et références restent dans `data/private/gate1/matching/`, exclu de Git et des images Docker :

- `selection_v1.json` : sélection de travail, passages cibles, citations, labels proposés, justifications et précautions de revue.
- `v1/matching_messages.json` : les 47 textes reconstruits, leurs dates originales, instants Unix, identifiants de canal et empreintes.
- `v1/matching_draft_v1.json` : les 30 paires au statut `DRAFT`, les empreintes de provenance et le bilan des contrôles.
- `v1/PAIRES_A_REVOIR.md` : dossier de lecture avec les deux textes complets, les faits ciblés et les changements proposés pour chaque paire.

L’auteur humain reste non renseigné. Le script prépare seulement des propositions `AI_PROPOSED` ; il ne convertit pas une relecture présumée en validation humaine. Les corrections devront être conservées sous une nouvelle version, suivant le [protocole d’annotation](PROTOCOLE_ANNOTATION.md).

## Commandes et contrôles

Prérequis : Python 3 et bibliothèque standard, export local, sélection privée et scripts du projet. Depuis la racine :

```bash
python3 -m unittest discover -s tests/unit -p 'test_*.py' -v
python3 scripts/prepare_matching_review.py --file docs/result.json --selection data/private/gate1/matching/selection_v1.json --output-dir data/private/gate1/matching/v1
```

Le [script de préparation](../scripts/prepare_matching_review.py) vérifie l’empreinte de l’export, puis relit progressivement les messages sélectionnés. Il contrôle notamment :

- Présence et unicité des sources, empreintes des textes et citations exactes.
- Passage cible explicite de chaque côté, labels autorisés et motifs renseignés.
- Absence de comparaison dupliquée, y compris dans le sens inverse, à passages cibles identiques.
- Changements étayés des deux côtés pour `UPDATE` et publication de droite non antérieure à celle de gauche.
- Absence de contradiction entre une chaîne de propositions de même fait et une proposition de faits distincts, pour les cibles déclarées.
- Cohérence des partitions éventuellement renseignées sur les publications liées.
- Conservation des fichiers existants : une sortie différente bloque l’écriture avant de produire de nouveaux fichiers.

Ces contrôles sont formels. Ils ne valident pas le sens d’une citation, l’identité réelle d’une victime ou l’exhaustivité des liens entre faits. Une relance identique doit retrouver le même résultat ; une sélection ou une revue modifiée utilise un nouveau répertoire de sortie.

Résultat attendu pour la sélection actuelle : `pairs=30`, `source_messages=47`, 30 brouillons, aucune validation humaine et aucune partition attribuée. La suite comprend **32 tests réussis**, dont 12 portant sur ce jeu de rapprochement.

## Groupes et partitions à finaliser

Les publications comparées forment actuellement 18 composantes de liaison au niveau message. Il s’agit de groupes conservateurs pour préparer le partitionnement : une paire, même négative ou incertaine, ne doit pas disséminer ses publications entre les jeux.

Ces composantes restent provisoires. La revue peut découvrir d’autres mentions du même fait ; les liens avec le jeu d’extraction doivent aussi être intégrés. Aucun ratio de partition, seuil de similarité ou critère de qualité n’est fixé à partir de ce seul petit échantillon.

## Contrôle de sortie de cette tâche

- [x] Constituer une première sélection distincte de paires à partir de l’export réel.
- [x] Inclure mêmes faits, actualisations, faits distincts proches et cas incertains.
- [x] Préciser les passages comparés dans les messages contenant plusieurs faits.
- [x] Préparer des labels proposés, raisons et preuves, sans validation humaine implicite.
- [x] Contrôler les sources, citations, doublons de paires, chronologie et contradictions déclarées.
- [ ] Faire revoir les paires par un opérateur identifié, corriger et enrichir les cas.
- [ ] Intégrer les groupes et recouvrements avec l’extraction avant de fixer les partitions.
- [ ] Geler les jeux et les objectifs chiffrés avant les évaluations finales.

La préparation du jeu de rapprochement est réalisée. La validation métier et le Gate 1 restent ouverts.
