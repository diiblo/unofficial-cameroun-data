# Exploration de la source Telegram

Date : 20 novembre 2026. Gate 1 : profilage réalisé, préparation des annotations en cours. Lecture de `docs/result.json` autorisée explicitement pour cette étape.

## Objectif et méthode

Identifier les formats réels de l’export avant de développer l’adaptateur d’import et préparer les jeux d’évaluation. Le script [profile_telegram_export.py](../scripts/profile_telegram_export.py) lit le tableau `messages` un objet à la fois, sans charger le fichier complet en mémoire. Il conserve des compteurs, les identifiants rencontrés, des longueurs et un réservoir borné de messages par format.

Le script est un outil exploratoire du Gate 1. Il ne réalise aucun import en base ni appel à Ollama. Le futur `HistoricalAdapter` et la normalisation métier restent à développer et à tester aux Gates suivants.

Prérequis : Python 3 avec la bibliothèque standard et l’export local. Aucune dépendance supplémentaire n’est nécessaire pour ces contrôles.

## Résultats observés

| Mesure | Résultat |
| --- | --- |
| Taille de l’export | 56 121 600 octets, soit environ 56 Mo. |
| Structure racine | Objet avec `name`, `type`, `id` et tableau `messages`. Type : `public_channel`. |
| Identité de canal | Champ racine `id`, entier `1942777860`. |
| Messages | 41 804 ; 41 804 identifiants `id` distincts. |
| Types | 41 773 publications `message`, 31 messages `service`. |
| Période de publication, selon Unix UTC | Du 21 août 2023 à 15:47:31 au 20 novembre 2026 à 14:16:38 UTC. |
| Champ `text` chaîne | 38 310 messages. |
| Champ `text` liste | 3 494 messages ; listes mêlant chaînes et objets d’entités. |
| Texte vide ou blanc après reconstruction | 22 845 messages. |
| Texte non vide après reconstruction | 18 959 messages ; cela ne préjuge pas de leur pertinence métier. |
| Identifiants, dates et texte | Aucun identifiant invalide ou dupliqué, date absente/invalide ou format de texte non pris en charge détecté par les contrôles du script sur cet export. |

Les 41 773 champs `from_id` rencontrés correspondent au canal racine. Le champ secondaire `message_id` apparaît 17 fois, dans des messages de service `pin_message` : c’est une référence de message épinglé. L’identifiant de la publication à importer est `messages[].id`.

Dans les textes mixtes, 12 285 éléments sont des chaînes et 8 884 des objets. Les entités observées comprennent notamment liens, téléphones, courriels, mentions, hashtags et formats de texte. La reconstruction concatène les chaînes et les valeurs `text` des objets dans leur ordre, sans inventer de séparateur.

Le texte reconstruit a une longueur médiane de 0 caractère, un p95 de 992, un p99 de 1 750 et un maximum de 4 095, sur les 41 804 messages. Le maximum observé ne prouve ni l’absence de troncature dans la source ni le besoin de chunking. La limite de contexte effective sera mesurée au Gate 5.

## Contrat source à implémenter

| Champ observé | Usage retenu ou contrôle requis |
| --- | --- |
| Racine `id` | Identité stable du canal ; conserver aussi les métadonnées racine dans la provenance d’import. |
| `messages[].id` | Identité du message dans le canal. |
| `messages[].message_id` | Référence de certains messages de service ; ne pas l’utiliser comme clé d’import du message courant. |
| `text` chaîne ou liste | Reconstruire le texte selon le format observé ; conserver intégralement le payload et ses entités. |
| `type` et `action` | Distinguer publications et actions de service ; un message de service reste conservé sans événement inventé. |
| `date_unixtime` | Convertir l’horodatage Unix en instant UTC pour `published_at`, avec contrôle de validité. |
| `date` | Conserver la chaîne originale ; ne pas lui attribuer silencieusement un fuseau. |
| `edited_unixtime`, `edited` | Conserver les métadonnées ; convertir l’instant Unix valide et préserver la chaîne originale. |
| `photo`, `file`, `media_type`, métadonnées associées | Conserver la référence disponible ; les fichiers non inclus ne sont pas accessibles pour une analyse visuelle. |
| `reactions` et autres métadonnées variables | Conserver dans le RAW. Définir au Gate 3 les champs du hash sémantique afin qu’une évolution de réaction ne soit pas assimilée à tort à une nouvelle version du fait rapporté. |

Toutes les dates `date` observées sont sans fuseau. Par rapport à `date_unixtime`, 17 518 ont un décalage de 3 600 secondes et 24 286 de 7 200 secondes. Cette alternance est compatible avec un changement saisonnier de fuseau d’export, sans suffire à identifier ce fuseau. Les dates relatives des récits nécessiteront une politique explicite de fuseau de source au Gate 6 ; le pays d’un événement ne suffit pas à la déduire.

Des métadonnées d’édition sont présentes dans 41 759 messages, mais leur présence ne prouve pas une modification du texte. Le fichier contient une seule version observée par identifiant : le comportement entre exports successifs et les anciennes versions ne peuvent pas être démontrés avec ce seul export. Les tests d’édition devront donc être complétés avec des fixtures.

L’export comporte 39 720 messages avec métadonnées média : 16 899 avec texte non vide et 22 821 sans texte. Les 33 187 références `photo` et les 6 533 références `file` signalent des fichiers non inclus. La V1 ne doit pas leur attribuer un fait à partir d’un contenu visuel inaccessible.

## Échantillon et pistes de rapprochement

Le script a préparé 100 messages par échantillonnage à réservoir, graine `20261120`, puis sélection équilibrée entre formats exclusifs :

| Format exploratoire | Messages dans l’export | Messages sélectionnés |
| --- | --- | --- |
| Publication sans texte | 22 814 | 17 |
| Texte de 4 000 caractères ou plus | 46 | 17 |
| Média avec texte simple, hors strate longue | 13 821 | 17 |
| Texte mixte, hors strate longue | 3 490 | 17 |
| Texte simple sans média, hors strate longue | 1 602 | 16 |
| Message de service | 31 | 16 |

Cet échantillon explore les formats et surreprésente volontairement les cas rares. Il ne représente pas la distribution des catégories métier. Après annotation, il faudra vérifier et compléter la couverture des catégories, régions, périodes, récits multi-faits et formulations difficiles avant de l’utiliser comme benchmark.

Trente suggestions de paires sont produites à partir du chevauchement lexical des textes de l’échantillon. Leur score sert uniquement à proposer des éléments à examiner ; aucun label de doublon ou d’actualisation n’est déduit. Ces suggestions ne constituent pas le jeu distinct de matching exigé par les spécifications. Ce jeu doit être constitué et enrichi avec des récits du même fait, des mises à jour, des faits distincts proches et des cas incertains.

Le [protocole d’annotation](PROTOCOLE_ANNOTATION.md) précise les champs à remplir, les labels et la séparation des jeux.

Les [100 annotations initiales proposées](01-Annotations_Initiales.md) sont désormais préparées dans un fichier distinct et contrôlées techniquement. Elles restent toutes au stade `DRAFT`, avec neuf cas non tranchés ; l’échantillon original et les pistes de paires restent non annotés.

## Fichiers et commandes

Les textes et références de messages restent locaux dans `data/private/gate1/`, exclu de Git et des builds Docker :

- `profile.json` : métriques, empreinte SHA-256 de l’export et paramètres d’échantillonnage.
- `extraction_sample.json` : 100 messages avec texte reconstruit et annotation `UNANNOTATED`.
- `matching_pairs_to_review.json` : 30 pistes lexicales avec label non renseigné.

Les références de canaux et les textes de personnes ne sont pas recopiés dans les tests synthétiques. Les jeux privés ne sont pas anonymisés par simple placement dans ce répertoire ; leur éventuelle diffusion exige une anonymisation vérifiée.

Les exemples synthétiques utilisables par les tests unitaires et le futur adaptateur RAW (Gate 3) sont versionnés sous `tests/fixtures/`. Ils sont fabriqués, sans copie de messages de l’export, et sont maintenant complétés par des [fixtures dérivées des structures réelles puis réécrites](01-Fixtures_Sources.md).

- `tests/fixtures/export_cases.json` : illustre services, médias avec/sans légende, entités de texte mixtes, transferts, réponses, réactions et textes longs. La couverture des 27 motifs n’est pas démontrée par le simple nombre d’exemples.
- `tests/fixtures/edition/` : export initial (`v1_initial.json`), réimport identique (`v2_identical.json`), texte édité (`v2_edited_text.json`), mise à jour de métadonnées seules (`v2_metadata_change_only.json`) et ajout incrémental (`v2_incremental_new_message.json`).
- `tests/fixtures/edition/v1_link.json` et `v2_edited_link.json` : destination d’un lien modifiée sans changement du texte affiché.
- `tests/fixtures/source_shapes/` : 23 messages aux structures conservées, toutes valeurs de contenu réécrites, et manifeste des 27 motifs couverts ; provenance originale privée.

Depuis la racine du projet :

```bash
python3 -m unittest discover -s tests/unit -p 'test_*.py' -v
python3 scripts/profile_telegram_export.py --file docs/result.json --output-dir data/private/gate1
```

Résultat du profilage attendu pour cet export : `message_count=41804`, `sample_count=100`, `pair_suggestions=30`. Une relance identique réutilise les fichiers existants. Si une sortie diffère, notamment après un début d’annotation, la commande refuse de l’écraser : utiliser un autre `--output-dir` pour une nouvelle version.

Contrôles effectués le 20 novembre 2026 : **36 tests synthétiques réussis** (10 sur le profilage, 10 sur les annotations, 12 sur les paires de rapprochement, 4 sur les fixtures et scénarios d'édition), relance du profilage avec sorties identiques, 100 identifiants d’échantillon uniques, références des 30 paires valides, annotations et labels toujours non renseignés. Les liens locaux des documents Markdown sont valides et les règles Git excluent les sources, échantillons privés et secrets tout en conservant la documentation et `.env.example`.

Le lecteur signale un JSON incomplet ou invalide, une entrée non objet, une clé dupliquée, une liste `messages` absente ou un élément dépassant la limite de profilage. Ces incidents doivent être examinés ; aucun résultat partiel ne vaut validation d’import.

## Contrôle de sortie du Gate 1

- [x] Structure racine, identité de canal, identifiants et formats de texte profilés.
- [x] Dates, éditions, médias et limites de l’export documentés.
- [x] Profilage reproductible et lecteur exploratoire contrôlé sur des cas synthétiques.
- [x] Échantillon initial de 100 messages et pistes de paires préparés localement.
- [ ] Annotations d’extraction revues par un opérateur identifié et couverture métier complétée.
- [ ] Jeu distinct de paires annotées constitué, incluant mises à jour et faits distincts très proches.
- [ ] Groupes d’événements et partitions calibration/évaluation fixés sans fuite.
- [x] Fixtures dérivées de structures réelles et réécrites, complétant les scénarios synthétiques ; voir la [fiche des fixtures](01-Fixtures_Sources.md).
- [ ] Objectifs chiffrés des Gates 5, 7 et 8 arrêtés avant les tests finaux ; les valeurs proposées restent à confirmer.

Le Gate 1 reste en cours tant que ces éléments ne sont pas validés. Aucun benchmark de modèle ni traitement de l’historique en base n’a été effectué à cette étape.
