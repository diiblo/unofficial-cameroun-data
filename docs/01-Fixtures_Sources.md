# Fixtures de formats sources et scénarios d’édition

Date : 21 novembre 2026. Cette étape complète la [revue des premiers exemples](01-Revue_Fixtures.md). Les fixtures servent au contrat de lecture du futur adaptateur ; leurs textes réécrits ne constituent pas un jeu de vérité terrain pour l’IA.

## Fichiers et usages

| Fichiers | Origine et usage |
| --- | --- |
| `tests/fixtures/export_cases.json` | Exemples entièrement fabriqués, adaptés aux champs observés, pour les tests de lecture. |
| `tests/fixtures/source_shapes/export.json` et `manifest.json` | Structures de 23 messages réellement présents dans l’export, avec contenu, identifiants, dates et valeurs numériques réécrits. Le manifeste relie 27 motifs à leurs identifiants de test. |
| `tests/fixtures/edition/` | Sept exports synthétiques pour préparer les tests de réimport, édition, métadonnées, ajout et modification de destination d’un lien. |

Les annotations d’extraction et les paires de rapprochement restent dans `data/private/`, avec leurs vrais textes sources et leurs statuts de brouillon. Elles ne sont pas remplacées par ces fixtures.

## Couverture des structures réelles

| Motifs | Nombre |
| --- | --- |
| Création de canal, changement de photo, épinglage | 3 |
| Entités email, téléphone, lien, lien à libellé, mention, hashtag, commande, gras, italique, code et bloc préformaté | 11 |
| Photo avec ou sans texte | 2 |
| Vidéo avec ou sans légende | 2 |
| Fichier hors `media_type`, ici une image JPEG | 1 |
| Texte simple et texte long | 2 |
| Auteur, transfert, réponse, réactions, prix et autorisation de diffusion | 6 |
| **Total** | **27** |

Plusieurs motifs partagent un message : le jeu contient 23 messages. Cette couverture porte sur les motifs sélectionnés ; elle ne prouve pas la compatibilité avec tous les exports Telegram futurs.

Le [générateur de fixtures sources](../scripts/prepare_source_fixtures.py) conserve les clés, types, tailles et ordres des listes de chaque message retenu. Il réécrit textes, noms, adresses, liens, références de fichiers, identifiants, dates et nombres. Seuls les enums structurels connus, comme les types d’entité, sont conservés. Un champ, enum ou type inattendu dans un message retenu interrompt la génération.

Les liens et courriels utilisent `fixture.invalid`. Les dates sont fabriquées, avec un décalage d’une heure en janvier et de deux heures en juillet par rapport à l’instant Unix UTC. Les références vers les messages sont remappées ; une publication non sélectionnée devient une référence de test externe au sous-ensemble. Les valeurs de contenu ne peuvent pas servir à évaluer la qualité d’extraction métier.

## Provenance privée et vérification

La correspondance avec les messages originaux reste exclusivement dans `data/private/gate1/fixtures/provenance_v1.json`, avec les empreintes de l’export et des payloads sélectionnés. Aucun identifiant original ni empreinte individuelle originale n’est publié dans le manifeste des fixtures.

Avant versionnement, les 23 payloads ont été comparés aux sources : mêmes clés et types, textes et métadonnées identifiantes réécrits, empreintes cohérentes. Les tests utilisent aussi des chaînes canaris pour vérifier leur suppression et le refus des champs inconnus. Le procédé est limité aux schémas connus ; il ne certifie pas l’anonymisation de contenus arbitraires.

## Scénarios d’édition préparés

| Comparaison | Attente pour le futur import du Gate 3 |
| --- | --- |
| `v1_initial` → `v2_identical` | Réutiliser les mêmes publications et révisions. |
| `v1_initial` → `v2_edited_text` | Conserver l’ancienne version et créer une nouvelle révision du message édité. |
| `v1_initial` → `v2_metadata_change_only` | Conserver les réactions reçues sans assimiler leur évolution à une nouvelle information sémantique. Les champs du hash restent à formaliser au Gate 3. |
| `v1_initial` → `v2_incremental_new_message` | Ajouter la nouvelle publication sans dupliquer les précédentes. |
| `v1_link` → `v2_edited_link` | Détecter une modification de `href` malgré un texte affiché identique. Un hash du seul texte est insuffisant. |

Les tests actuels contrôlent les entrées et leurs différences. Ils ne réalisent pas encore l’import en base, l’attribution des révisions, le rapprochement ou les transactions de reprise : ces comportements seront vérifiés aux Gates 3 et 4.

## Commandes reproductibles

Depuis la racine du dépôt, avec Python et la bibliothèque standard :

```bash
python3 scripts/generate_fixtures.py
python3 scripts/prepare_source_fixtures.py --file docs/result.json
python3 -m unittest discover -s tests/unit -p 'test_*.py' -v
```

Le second générateur annonce `messages=23`, `cases=27` et `structure_preserved=true`. Une relance identique conserve les fichiers existants. Une sortie différente bloque l’écriture ; utiliser un nouveau `--output-dir` et un nouveau chemin `--provenance` sous `data/private/` pour une autre version.

**Bilan : 46 tests réussis**, dont huit sur la réécriture des sources et six sur les fixtures synthétiques et d’édition. Les 32 contrôles précédents restent réussis. La validation humaine, les partitions et l’adoption des critères chiffrés restent ouvertes dans la [checklist](CHECKLIST.md).
