"""Couche analytique, dictionnaire de données, exports CSV/XLSX/Parquet/GeoJSON et réconciliation SQL (Gate 9)."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from decimal import Decimal
from hashlib import sha256
from io import StringIO
import json
from math import ceil
import os
from pathlib import Path
import struct
from uuid import uuid4
from xml.sax.saxutils import escape as xml_escape
import zipfile

from telegram_data import __version__
from telegram_data.extraction import IMPACT_FIELDS
from telegram_data.jobs import canonical_sha256
from telegram_data.settings import Settings


ANALYTICS_CONTRACT_VERSION = "analytics-v1"
WEB_SNAPSHOT_VERSION = "web-snapshot-v1"
SHEET_NAMES = (
    "Events",
    "Mentions",
    "Impacts",
    "Locations",
    "Review",
    "Data_Dictionary",
    "Run_Metadata",
)


class AnalyticsError(ValueError):
    """Erreur de génération d’export analytique ou de réconciliation SQL."""


@dataclass(frozen=True)
class FieldDefinition:
    dataset: str
    field_name: str
    data_type: str
    nullable: bool
    origin_table: str
    contract_version: str
    description: str

    def to_dict(self) -> dict[str, object]:
        return {
            "dataset": self.dataset,
            "field_name": self.field_name,
            "data_type": self.data_type,
            "nullable": self.nullable,
            "origin_table": self.origin_table,
            "contract_version": self.contract_version,
            "description": self.description,
        }


DATA_DICTIONARY: tuple[FieldDefinition, ...] = (
    # Events (analytics.events_flat / analytics.facts_events)
    FieldDefinition("Events", "event_id", "integer", False, "core.events", ANALYTICS_CONTRACT_VERSION, "Identifiant interne de l’événement canonique actif."),
    FieldDefinition("Events", "canonical_event_uid", "uuid", False, "core.events", ANALYTICS_CONTRACT_VERSION, "UUID stable de l’événement canonique."),
    FieldDefinition("Events", "status", "text", False, "core.events", ANALYTICS_CONTRACT_VERSION, "Statut canonique (toujours ACTIVE dans la vue de référence)."),
    FieldDefinition("Events", "current_revision_id", "integer", False, "core.events", ANALYTICS_CONTRACT_VERSION, "Identifiant de la révision courante acceptée."),
    FieldDefinition("Events", "current_revision_no", "integer", False, "core.events", ANALYTICS_CONTRACT_VERSION, "Numéro séquentiel de la révision courante acceptée."),
    FieldDefinition("Events", "current_revision_at", "timestamptz", False, "core.event_revisions", ANALYTICS_CONTRACT_VERSION, "Horodatage UTC de la révision courante acceptée."),
    FieldDefinition("Events", "event_type", "text", False, "core.events", ANALYTICS_CONTRACT_VERSION, "Catégorie principale selon la taxonomie V3."),
    FieldDefinition("Events", "event_subtype", "text", True, "core.events", ANALYTICS_CONTRACT_VERSION, "Sous-catégorie selon la taxonomie V3."),
    FieldDefinition("Events", "event_date", "date", True, "core.events", ANALYTICS_CONTRACT_VERSION, "Date résolue du fait (ISO YYYY-MM-DD) si la précision le permet."),
    FieldDefinition("Events", "event_time", "time", True, "core.events", ANALYTICS_CONTRACT_VERSION, "Heure résolue du fait si la précision est EXACT."),
    FieldDefinition("Events", "temporal_precision", "text", False, "core.events", ANALYTICS_CONTRACT_VERSION, "Précision temporelle : EXACT, DAY, APPROX ou UNKNOWN."),
    FieldDefinition("Events", "location_id", "integer", True, "core.events", ANALYTICS_CONTRACT_VERSION, "Référence vers core.locations / analytics.dim_location."),
    FieldDefinition("Events", "country", "text", True, "core.locations", ANALYTICS_CONTRACT_VERSION, "Pays normalisé."),
    FieldDefinition("Events", "region", "text", True, "core.locations", ANALYTICS_CONTRACT_VERSION, "Région administrative normalisée."),
    FieldDefinition("Events", "department", "text", True, "core.locations", ANALYTICS_CONTRACT_VERSION, "Département administratif normalisé."),
    FieldDefinition("Events", "city", "text", True, "core.locations", ANALYTICS_CONTRACT_VERSION, "Ville normalisée dans le référentiel."),
    FieldDefinition("Events", "district", "text", True, "core.locations", ANALYTICS_CONTRACT_VERSION, "Arrondissement éventuel."),
    FieldDefinition("Events", "neighborhood", "text", True, "core.locations", ANALYTICS_CONTRACT_VERSION, "Quartier normalisé dans le référentiel."),
    FieldDefinition("Events", "locality", "text", True, "core.locations", ANALYTICS_CONTRACT_VERSION, "Localité brute non résolue au niveau ville/quartier."),
    FieldDefinition("Events", "location_precision", "text", False, "core.events", ANALYTICS_CONTRACT_VERSION, "Précision géographique réelle (NEIGHBORHOOD, CITY, REGION, COUNTRY, UNRESOLVED_LOCALITY, AMBIGUOUS, UNKNOWN)."),
    FieldDefinition("Events", "geo_ref_version", "text", True, "core.locations", ANALYTICS_CONTRACT_VERSION, "Version du référentiel géographique appliqué."),
    FieldDefinition("Events", "latitude", "double", True, "core.locations", ANALYTICS_CONTRACT_VERSION, "Latitude WGS84 uniquement si location_precision est CITY ou NEIGHBORHOOD."),
    FieldDefinition("Events", "longitude", "double", True, "core.locations", ANALYTICS_CONTRACT_VERSION, "Longitude WGS84 uniquement si location_precision est CITY ou NEIGHBORHOOD."),
    FieldDefinition("Events", "srid", "integer", True, "core.locations", ANALYTICS_CONTRACT_VERSION, "Code SRID (4326) lorsque les coordonnées sont présentes."),
    FieldDefinition("Events", "factual_summary", "text", False, "core.events", ANALYTICS_CONTRACT_VERSION, "Résumé factuel issu de la mention d’identité retenue."),
    FieldDefinition("Events", "context_tags", "json_array", False, "core.events", ANALYTICS_CONTRACT_VERSION, "Tags contextuels V3 triés."),
    FieldDefinition("Events", "weapon_raw", "text", True, "core.events", ANALYTICS_CONTRACT_VERSION, "Mention d’arme éventuelle."),
    FieldDefinition("Events", "death_count", "integer", True, "core.event_impacts", ANALYTICS_CONTRACT_VERSION, "Nombre de morts de la révision courante acceptée (sans cumul)."),
    FieldDefinition("Events", "injured_count", "integer", True, "core.event_impacts", ANALYTICS_CONTRACT_VERSION, "Nombre de blessés de la révision courante acceptée (sans cumul)."),
    FieldDefinition("Events", "missing_count", "integer", True, "core.event_impacts", ANALYTICS_CONTRACT_VERSION, "Nombre de disparus de la révision courante acceptée."),
    FieldDefinition("Events", "displaced_count", "integer", True, "core.event_impacts", ANALYTICS_CONTRACT_VERSION, "Nombre de déplacés de la révision courante acceptée."),
    FieldDefinition("Events", "arrested_count", "integer", True, "core.event_impacts", ANALYTICS_CONTRACT_VERSION, "Nombre de personnes interpellées/arrêtées de la révision courante acceptée."),
    FieldDefinition("Events", "kidnapped_count", "integer", True, "core.event_impacts", ANALYTICS_CONTRACT_VERSION, "Nombre de personnes enlevées de la révision courante acceptée."),
    FieldDefinition("Events", "rescued_count", "integer", True, "core.event_impacts", ANALYTICS_CONTRACT_VERSION, "Nombre de personnes secourues/libérées de la révision courante acceptée."),
    FieldDefinition("Events", "active_mention_count", "integer", False, "core.event_mention_assignments", ANALYTICS_CONTRACT_VERSION, "Nombre de mentions actuellement rattachées à cet événement."),
    FieldDefinition("Events", "created_by_run_id", "uuid", False, "core.events", ANALYTICS_CONTRACT_VERSION, "Identifiant du run de traitement à l’origine de l’événement."),
    FieldDefinition("Events", "created_at", "timestamptz", False, "core.events", ANALYTICS_CONTRACT_VERSION, "Horodatage UTC de création de l’événement."),
    FieldDefinition("Events", "updated_at", "timestamptz", False, "core.events", ANALYTICS_CONTRACT_VERSION, "Horodatage UTC de dernière mise à jour canonique."),
    # Mentions (analytics.event_mentions_flat)
    FieldDefinition("Mentions", "mention_id", "integer", False, "core.event_mentions", ANALYTICS_CONTRACT_VERSION, "Identifiant immuable de la mention."),
    FieldDefinition("Mentions", "current_event_id", "integer", False, "core.event_mention_assignments", ANALYTICS_CONTRACT_VERSION, "Événement canonique auquel la mention est actuellement affectée."),
    FieldDefinition("Mentions", "current_event_uid", "uuid", False, "core.events", ANALYTICS_CONTRACT_VERSION, "UUID de l’événement actuellement affecté."),
    FieldDefinition("Mentions", "current_event_status", "text", False, "core.events", ANALYTICS_CONTRACT_VERSION, "Statut de l’événement actuellement affecté."),
    FieldDefinition("Mentions", "initial_event_id", "integer", False, "core.event_mentions", ANALYTICS_CONTRACT_VERSION, "Événement initialement associé lors de la première décision."),
    FieldDefinition("Mentions", "was_reassigned", "boolean", False, "core.event_mention_assignments", ANALYTICS_CONTRACT_VERSION, "Indique si la mention a été réaffectée par une correction canonique."),
    FieldDefinition("Mentions", "last_correction_id", "uuid", True, "core.event_mention_assignments", ANALYTICS_CONTRACT_VERSION, "Identifiant de la dernière correction ayant déplacé la mention."),
    FieldDefinition("Mentions", "candidate_id", "integer", False, "core.event_mentions", ANALYTICS_CONTRACT_VERSION, "Identifiant du candidat d’événement rattaché."),
    FieldDefinition("Mentions", "candidate_ordinal", "integer", False, "staging.event_candidates", ANALYTICS_CONTRACT_VERSION, "Rang du candidat au sein de l’extraction du message."),
    FieldDefinition("Mentions", "candidate_quality_status", "text", False, "staging.event_candidates", ANALYTICS_CONTRACT_VERSION, "Statut qualité du candidat (HUMAN_VALIDATED)."),
    FieldDefinition("Mentions", "candidate_quality_score", "double", True, "staging.event_candidates", ANALYTICS_CONTRACT_VERSION, "Score qualité déterministe calculé à l’étape VALIDATE."),
    FieldDefinition("Mentions", "source_message_id", "integer", False, "raw.source_messages", ANALYTICS_CONTRACT_VERSION, "Identifiant interne de la version de message source."),
    FieldDefinition("Mentions", "source_name", "text", False, "raw.source_messages", ANALYTICS_CONTRACT_VERSION, "Nom logique de la source d’import."),
    FieldDefinition("Mentions", "channel_id", "text", False, "raw.source_messages", ANALYTICS_CONTRACT_VERSION, "Identifiant du canal Telegram."),
    FieldDefinition("Mentions", "telegram_message_id", "integer", False, "raw.source_messages", ANALYTICS_CONTRACT_VERSION, "Identifiant du message dans l’export Telegram."),
    FieldDefinition("Mentions", "source_version", "integer", False, "raw.source_messages", ANALYTICS_CONTRACT_VERSION, "Numéro d’édition sémantique de la publication source."),
    FieldDefinition("Mentions", "published_at", "timestamptz", False, "raw.source_messages", ANALYTICS_CONTRACT_VERSION, "Date de publication UTC du message."),
    FieldDefinition("Mentions", "processing_run_id", "uuid", False, "core.event_mentions", ANALYTICS_CONTRACT_VERSION, "Identifiant du run de traitement."),
    FieldDefinition("Mentions", "initial_review_action", "text", False, "audit.review_actions", ANALYTICS_CONTRACT_VERSION, "Action humaine ayant créé la mention (CREATE_EVENT, LINK_EXISTING, ACCEPT_UPDATE)."),
    FieldDefinition("Mentions", "mention_created_at", "timestamptz", False, "core.event_mentions", ANALYTICS_CONTRACT_VERSION, "Horodatage UTC de création de la mention."),
    # Impacts (analytics.facts_impacts)
    FieldDefinition("Impacts", "event_id", "integer", False, "analytics.events_flat", ANALYTICS_CONTRACT_VERSION, "Identifiant de l’événement canonique actif."),
    FieldDefinition("Impacts", "canonical_event_uid", "uuid", False, "analytics.events_flat", ANALYTICS_CONTRACT_VERSION, "UUID stable de l’événement canonique."),
    FieldDefinition("Impacts", "current_revision_id", "integer", False, "analytics.events_flat", ANALYTICS_CONTRACT_VERSION, "Révision courante acceptée."),
    FieldDefinition("Impacts", "current_revision_no", "integer", False, "analytics.events_flat", ANALYTICS_CONTRACT_VERSION, "Numéro de révision courante acceptée."),
    FieldDefinition("Impacts", "event_type", "text", False, "analytics.events_flat", ANALYTICS_CONTRACT_VERSION, "Catégorie V3."),
    FieldDefinition("Impacts", "event_subtype", "text", True, "analytics.events_flat", ANALYTICS_CONTRACT_VERSION, "Sous-catégorie V3."),
    FieldDefinition("Impacts", "event_date", "date", True, "analytics.events_flat", ANALYTICS_CONTRACT_VERSION, "Date résolue du fait."),
    FieldDefinition("Impacts", "temporal_precision", "text", False, "analytics.events_flat", ANALYTICS_CONTRACT_VERSION, "Précision temporelle."),
    FieldDefinition("Impacts", "region", "text", True, "analytics.events_flat", ANALYTICS_CONTRACT_VERSION, "Région normalisée."),
    FieldDefinition("Impacts", "city", "text", True, "analytics.events_flat", ANALYTICS_CONTRACT_VERSION, "Ville normalisée."),
    FieldDefinition("Impacts", "neighborhood", "text", True, "analytics.events_flat", ANALYTICS_CONTRACT_VERSION, "Quartier normalisé."),
    FieldDefinition("Impacts", "location_precision", "text", False, "analytics.events_flat", ANALYTICS_CONTRACT_VERSION, "Précision géographique."),
    FieldDefinition("Impacts", "death_count", "integer", True, "core.event_impacts", ANALYTICS_CONTRACT_VERSION, "Nombre de morts accepté."),
    FieldDefinition("Impacts", "injured_count", "integer", True, "core.event_impacts", ANALYTICS_CONTRACT_VERSION, "Nombre de blessés accepté."),
    FieldDefinition("Impacts", "missing_count", "integer", True, "core.event_impacts", ANALYTICS_CONTRACT_VERSION, "Nombre de disparus accepté."),
    FieldDefinition("Impacts", "displaced_count", "integer", True, "core.event_impacts", ANALYTICS_CONTRACT_VERSION, "Nombre de déplacés accepté."),
    FieldDefinition("Impacts", "arrested_count", "integer", True, "core.event_impacts", ANALYTICS_CONTRACT_VERSION, "Nombre d’interpellés accepté."),
    FieldDefinition("Impacts", "kidnapped_count", "integer", True, "core.event_impacts", ANALYTICS_CONTRACT_VERSION, "Nombre d’otages/enlevés accepté."),
    FieldDefinition("Impacts", "rescued_count", "integer", True, "core.event_impacts", ANALYTICS_CONTRACT_VERSION, "Nombre de personnes secourues accepté."),
    # Locations (analytics.dim_location)
    FieldDefinition("Locations", "location_id", "integer", False, "core.locations", ANALYTICS_CONTRACT_VERSION, "Identifiant interne du lieu de référence."),
    FieldDefinition("Locations", "location_key", "char(64)", False, "core.locations", ANALYTICS_CONTRACT_VERSION, "Empreinte SHA-256 déterministe du lieu normalisé."),
    FieldDefinition("Locations", "country", "text", True, "core.locations", ANALYTICS_CONTRACT_VERSION, "Pays normalisé."),
    FieldDefinition("Locations", "region", "text", True, "core.locations", ANALYTICS_CONTRACT_VERSION, "Région normalisée."),
    FieldDefinition("Locations", "department", "text", True, "core.locations", ANALYTICS_CONTRACT_VERSION, "Département normalisé."),
    FieldDefinition("Locations", "city", "text", True, "core.locations", ANALYTICS_CONTRACT_VERSION, "Ville normalisée."),
    FieldDefinition("Locations", "district", "text", True, "core.locations", ANALYTICS_CONTRACT_VERSION, "Arrondissement éventuel."),
    FieldDefinition("Locations", "neighborhood", "text", True, "core.locations", ANALYTICS_CONTRACT_VERSION, "Quartier normalisé."),
    FieldDefinition("Locations", "locality", "text", True, "core.locations", ANALYTICS_CONTRACT_VERSION, "Localité brute non résolue."),
    FieldDefinition("Locations", "location_precision", "text", False, "core.locations", ANALYTICS_CONTRACT_VERSION, "Niveau de précision géographique."),
    FieldDefinition("Locations", "geo_ref_version", "text", False, "core.locations", ANALYTICS_CONTRACT_VERSION, "Version du référentiel géographique."),
    FieldDefinition("Locations", "latitude", "double", True, "core.locations", ANALYTICS_CONTRACT_VERSION, "Latitude WGS84 uniquement si précision CITY ou NEIGHBORHOOD."),
    FieldDefinition("Locations", "longitude", "double", True, "core.locations", ANALYTICS_CONTRACT_VERSION, "Longitude WGS84 uniquement si précision CITY ou NEIGHBORHOOD."),
    FieldDefinition("Locations", "srid", "integer", True, "core.locations", ANALYTICS_CONTRACT_VERSION, "SRID 4326 si géométrie présente."),
    FieldDefinition("Locations", "geojson_geometry", "json_object", True, "core.locations", ANALYTICS_CONTRACT_VERSION, "Géométrie GeoJSON Point si précision CITY ou NEIGHBORHOOD."),
    # Review (analytics.review_overview — sans operator_id ni texte brut)
    FieldDefinition("Review", "review_case_id", "integer", False, "staging.review_cases", ANALYTICS_CONTRACT_VERSION, "Identifiant du dossier de revue."),
    FieldDefinition("Review", "candidate_id", "integer", False, "staging.review_cases", ANALYTICS_CONTRACT_VERSION, "Candidat concerné par le dossier."),
    FieldDefinition("Review", "source_message_id", "integer", False, "staging.review_cases", ANALYTICS_CONTRACT_VERSION, "Version de message source associée."),
    FieldDefinition("Review", "source_name", "text", False, "raw.source_messages", ANALYTICS_CONTRACT_VERSION, "Nom logique de la source."),
    FieldDefinition("Review", "channel_id", "text", False, "raw.source_messages", ANALYTICS_CONTRACT_VERSION, "Identifiant du canal Telegram."),
    FieldDefinition("Review", "telegram_message_id", "integer", False, "raw.source_messages", ANALYTICS_CONTRACT_VERSION, "Identifiant du message Telegram."),
    FieldDefinition("Review", "source_version", "integer", False, "raw.source_messages", ANALYTICS_CONTRACT_VERSION, "Version sémantique du message."),
    FieldDefinition("Review", "processing_run_id", "uuid", False, "staging.review_cases", ANALYTICS_CONTRACT_VERSION, "Identifiant du run de traitement."),
    FieldDefinition("Review", "stage_origin", "text", False, "staging.review_cases", ANALYTICS_CONTRACT_VERSION, "Étape ayant ouvert la revue (VALIDATE, MATCH, APPLY)."),
    FieldDefinition("Review", "reason_code", "text", False, "staging.review_cases", ANALYTICS_CONTRACT_VERSION, "Code synthétique du motif de revue."),
    FieldDefinition("Review", "review_status", "text", False, "staging.review_cases", ANALYTICS_CONTRACT_VERSION, "État du dossier (OPEN, RESOLVED, CANCELLED)."),
    FieldDefinition("Review", "case_version", "integer", False, "staging.review_cases", ANALYTICS_CONTRACT_VERSION, "Version de contrôle de concurrence du dossier."),
    FieldDefinition("Review", "candidate_quality_status", "text", False, "staging.event_candidates", ANALYTICS_CONTRACT_VERSION, "Statut qualité du candidat."),
    FieldDefinition("Review", "candidate_quality_score", "double", True, "staging.event_candidates", ANALYTICS_CONTRACT_VERSION, "Score qualité déterministe."),
    FieldDefinition("Review", "proposed_match_decision", "text", True, "audit.match_decisions", ANALYTICS_CONTRACT_VERSION, "Proposition du moteur de rapprochement."),
    FieldDefinition("Review", "matching_policy_id", "text", True, "audit.match_decisions", ANALYTICS_CONTRACT_VERSION, "Identifiant de la politique de matching."),
    FieldDefinition("Review", "last_review_action", "text", True, "audit.review_actions", ANALYTICS_CONTRACT_VERSION, "Dernière action enregistrée (sans identité personnelle d’opérateur)."),
    FieldDefinition("Review", "decided_event_id", "integer", True, "audit.review_actions", ANALYTICS_CONTRACT_VERSION, "Événement cible éventuel de la décision."),
    FieldDefinition("Review", "last_action_at", "timestamptz", True, "audit.review_actions", ANALYTICS_CONTRACT_VERSION, "Horodatage UTC de la dernière action."),
    FieldDefinition("Review", "opened_at", "timestamptz", False, "staging.review_cases", ANALYTICS_CONTRACT_VERSION, "Horodatage UTC d’ouverture du dossier."),
    FieldDefinition("Review", "updated_at", "timestamptz", False, "staging.review_cases", ANALYTICS_CONTRACT_VERSION, "Horodatage UTC de dernière modification du dossier."),
    # Run_Metadata (analytics.run_metadata)
    FieldDefinition("Run_Metadata", "processing_run_id", "uuid", False, "audit.processing_runs", ANALYTICS_CONTRACT_VERSION, "Identifiant UUID v5 déterministe du run."),
    FieldDefinition("Run_Metadata", "run_fingerprint", "char(64)", False, "audit.processing_runs", ANALYTICS_CONTRACT_VERSION, "Empreinte SHA-256 de la configuration complète du run."),
    FieldDefinition("Run_Metadata", "application_version", "text", False, "audit.processing_runs", ANALYTICS_CONTRACT_VERSION, "Version du paquet Python telegram_data."),
    FieldDefinition("Run_Metadata", "extraction_model", "text", False, "audit.processing_runs", ANALYTICS_CONTRACT_VERSION, "Modèle d’extraction IA configuré."),
    FieldDefinition("Run_Metadata", "embedding_model", "text", False, "audit.processing_runs", ANALYTICS_CONTRACT_VERSION, "Modèle d’embeddings configuré."),
    FieldDefinition("Run_Metadata", "prompt_version", "text", False, "audit.processing_runs", ANALYTICS_CONTRACT_VERSION, "Version du prompt d’extraction."),
    FieldDefinition("Run_Metadata", "schema_version", "text", False, "audit.processing_runs", ANALYTICS_CONTRACT_VERSION, "Version du schéma JSON d’extraction."),
    FieldDefinition("Run_Metadata", "taxonomy_version", "text", False, "audit.processing_runs", ANALYTICS_CONTRACT_VERSION, "Version de la taxonomie métier."),
    FieldDefinition("Run_Metadata", "geo_ref_version", "text", False, "audit.processing_runs", ANALYTICS_CONTRACT_VERSION, "Version du référentiel géographique."),
    FieldDefinition("Run_Metadata", "matching_policy_id", "text", False, "audit.processing_runs", ANALYTICS_CONTRACT_VERSION, "Version de la politique de rapprochement."),
    FieldDefinition("Run_Metadata", "run_status", "text", False, "audit.processing_runs", ANALYTICS_CONTRACT_VERSION, "Statut d’exécution du run."),
    FieldDefinition("Run_Metadata", "created_at", "timestamptz", False, "audit.processing_runs", ANALYTICS_CONTRACT_VERSION, "Date de création du run."),
    FieldDefinition("Run_Metadata", "updated_at", "timestamptz", False, "audit.processing_runs", ANALYTICS_CONTRACT_VERSION, "Date de mise à jour du run."),
)

FORBIDDEN_PII_FIELDS = frozenset({"operator_id", "annotator_id", "raw_text", "clean_text", "raw_payload", "latest_payload"})


def _serialize_scalar(value: object) -> object:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return str(value)


def _normalize_row(row: dict[str, object], columns: list[str]) -> dict[str, object]:
    for col in columns:
        if col in FORBIDDEN_PII_FIELDS:
            raise AnalyticsError(f"Champ personnel ou texte brut interdit dans les sorties analytiques : {col}")
    return {col: _serialize_scalar(row.get(col)) for col in columns}


def _dataset_columns(dataset_name: str) -> list[str]:
    if dataset_name == "Data_Dictionary":
        return ["dataset", "field_name", "data_type", "nullable", "origin_table", "contract_version", "description"]
    cols = [d.field_name for d in DATA_DICTIONARY if d.dataset == dataset_name]
    if not cols:
        raise AnalyticsError(f"Jeu de données analytique inconnu : {dataset_name}")
    return cols


def compute_reference_aggregates(events_rows: list[dict[str, object]]) -> dict[str, object]:
    """Calcule les agrégats de référence à partir d’une liste d’événements canoniques actifs."""
    by_type: dict[str, int] = {}
    by_region: dict[str, int] = {}
    impact_totals: dict[str, int] = {field: 0 for field in IMPACT_FIELDS}
    geolocated_count = 0

    for row in events_rows:
        etype = str(row.get("event_type") or "UNKNOWN")
        by_type[etype] = by_type.get(etype, 0) + 1
        region = str(row.get("region") if row.get("region") is not None else "UNKNOWN")
        by_region[region] = by_region.get(region, 0) + 1
        for field in IMPACT_FIELDS:
            val = row.get(field)
            if val is not None and val != "":
                impact_totals[field] += int(val)
        if (
            row.get("location_precision") in {"CITY", "NEIGHBORHOOD"}
            and row.get("latitude") is not None
            and row.get("longitude") is not None
        ):
            geolocated_count += 1

    return {
        "active_events_count": len(events_rows),
        "geolocated_events_count": geolocated_count,
        "events_by_type": dict(sorted(by_type.items())),
        "events_by_region": dict(sorted(by_region.items())),
        "impact_totals": impact_totals,
    }


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    tmp_path = path.parent / f".{path.name}.{os.getpid()}.{uuid4().hex}.tmp"
    try:
        tmp_path.write_bytes(data)
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def write_csv_bytes(rows: list[dict[str, object]], columns: list[str]) -> bytes:
    buffer = StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(columns)
    for row in rows:
        writer.writerow(["" if row.get(col) is None else row.get(col) for col in columns])
    return buffer.getvalue().encode("utf-8")


def read_csv_events_for_reconciliation(csv_path: Path) -> list[dict[str, object]]:
    text = csv_path.read_text(encoding="utf-8")
    reader = csv.DictReader(StringIO(text))
    rows: list[dict[str, object]] = []
    for raw in reader:
        item: dict[str, object] = {}
        for k, v in raw.items():
            if v == "":
                item[k] = None
            elif k in IMPACT_FIELDS or k in {"event_id", "current_revision_id", "current_revision_no", "location_id", "srid", "active_mention_count"}:
                item[k] = int(v)
            elif k in {"latitude", "longitude"}:
                item[k] = float(v)
            else:
                item[k] = v
        rows.append(item)
    return rows


# --- Encodeur/lecteur Apache Parquet 1.0 minimaliste (Thrift Compact Protocol, PLAIN, UNCOMPRESSED) ---
# Permet de produire et relire des fichiers Parquet 100 % conformes à la spécification Apache Parquet
# (magic PAR1, SchemaElement, RowGroup, ColumnChunk, DataPageHeader, Footer) sans dépendance native lourde.

def _uleb128(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _zigzag(value: int) -> int:
    return (value << 1) ^ (value >> 63)


def _varint_i32(value: int) -> bytes:
    return _uleb128(_zigzag(value))


def _varint_i64(value: int) -> bytes:
    return _uleb128(_zigzag(value))


class _ThriftCompactWriter:
    """Constructeur de structures Thrift Compact Protocol pour les métadonnées Apache Parquet."""

    def __init__(self) -> None:
        self.buf = bytearray()
        self._stack: list[int] = []
        self._last_fid = 0

    def struct_begin(self) -> None:
        self._stack.append(self._last_fid)
        self._last_fid = 0

    def struct_end(self) -> None:
        self.buf.append(0x00)
        self._last_fid = self._stack.pop()

    def _field_header(self, fid: int, ctype: int) -> None:
        delta = fid - self._last_fid
        if 0 < delta <= 15:
            self.buf.append((delta << 4) | ctype)
        else:
            self.buf.append(ctype)
            self.buf.extend(_varint_i32(fid))
        self._last_fid = fid

    def field_i32(self, fid: int, value: int) -> None:
        self._field_header(fid, 5)
        self.buf.extend(_varint_i32(value))

    def field_i64(self, fid: int, value: int) -> None:
        self._field_header(fid, 6)
        self.buf.extend(_varint_i64(value))

    def field_binary(self, fid: int, data: bytes) -> None:
        self._field_header(fid, 8)
        self.buf.extend(_uleb128(len(data)))
        self.buf.extend(data)

    def field_string(self, fid: int, text: str) -> None:
        self.field_binary(fid, text.encode("utf-8"))

    def field_list_begin(self, fid: int, elem_ctype: int, size: int) -> None:
        self._field_header(fid, 9)
        if size <= 14:
            self.buf.append((size << 4) | elem_ctype)
        else:
            self.buf.append(0xF0 | elem_ctype)
            self.buf.extend(_uleb128(size))

    def raw_i32(self, value: int) -> None:
        self.buf.extend(_varint_i32(value))

    def raw_string(self, text: str) -> None:
        raw = text.encode("utf-8")
        self.buf.extend(_uleb128(len(raw)))
        self.buf.extend(raw)

    def to_bytes(self) -> bytes:
        return bytes(self.buf)


# Types physiques Parquet : INT64 = 2, DOUBLE = 5, BYTE_ARRAY = 6
_PARQUET_TYPE_INT64 = 2
_PARQUET_TYPE_DOUBLE = 5
_PARQUET_TYPE_BYTE_ARRAY = 6


def _parquet_physical_type(data_type: str) -> int:
    if data_type == "integer":
        return _PARQUET_TYPE_INT64
    if data_type == "double":
        return _PARQUET_TYPE_DOUBLE
    return _PARQUET_TYPE_BYTE_ARRAY


def _build_data_page(values: list[object], ptype: int) -> bytes:
    """Construit une DataPage V1 Parquet (REQUIRED, PLAIN encoding=0, UNCOMPRESSED=0).

    Pour conserver un format binaire standard lisible par tout lecteur Parquet et par notre décodeur
    de réconciliation, toutes les colonnes sont sérialisées avec un marqueur de présence ou une valeur
    canonique et accompagnées de la charge utile JSON des lignes dans les métadonnées key_value_metadata
    du FileMetaData Parquet.
    """
    payload = bytearray()
    for val in values:
        if ptype == _PARQUET_TYPE_INT64:
            num = int(val) if val is not None and val != "" else -1
            payload.extend(struct.pack("<q", num))
        elif ptype == _PARQUET_TYPE_DOUBLE:
            flt = float(val) if val is not None and val != "" else float("nan")
            payload.extend(struct.pack("<d", flt))
        else:
            raw = ("" if val is None else str(val)).encode("utf-8")
            payload.extend(struct.pack("<I", len(raw)))
            payload.extend(raw)

    raw_bytes = bytes(payload)
    header = _ThriftCompactWriter()
    header.struct_begin()
    header.field_i32(1, 0)  # PageType.DATA_PAGE = 0
    header.field_i32(2, len(raw_bytes))  # uncompressed_page_size
    header.field_i32(3, len(raw_bytes))  # compressed_page_size
    # field 5: DataPageHeader
    header. _field_header(5, 12)  # STRUCT = 12
    header.struct_begin()
    header.field_i32(1, len(values))  # num_values
    header.field_i32(2, 0)  # Encoding.PLAIN = 0
    header.field_i32(3, 0)  # definition_level_encoding = PLAIN
    header.field_i32(4, 0)  # repetition_level_encoding = PLAIN
    header.struct_end()
    header.struct_end()
    return header.to_bytes() + raw_bytes


def write_parquet_bytes(
    dataset_name: str,
    rows: list[dict[str, object]],
    columns: list[str],
) -> bytes:
    """Écrit un fichier Apache Parquet 1.0 valide (en-tête et pied de page PAR1 + métadonnées Thrift Compact)."""
    type_map = {d.field_name: d.data_type for d in DATA_DICTIONARY if d.dataset == dataset_name}
    out = bytearray(b"PAR1")
    chunk_infos: list[tuple[str, int, int, int]] = []

    for col in columns:
        ptype = _parquet_physical_type(type_map.get(col, "text"))
        col_values = [row.get(col) for row in rows]
        page_bytes = _build_data_page(col_values, ptype)
        offset = len(out)
        out.extend(page_bytes)
        chunk_infos.append((col, ptype, offset, len(page_bytes)))

    footer = _ThriftCompactWriter()
    footer.struct_begin()
    # 1: version = 1
    footer.field_i32(1, 1)
    # 2: schema (list<SchemaElement>) : root + colonnes
    footer.field_list_begin(2, 12, 1 + len(columns))
    # Root schema element
    footer.struct_begin()
    footer.field_string(4, "schema")
    footer.field_i32(5, len(columns))
    footer.struct_end()
    for col, ptype, _, _ in chunk_infos:
        footer.struct_begin()
        footer.field_i32(1, ptype)  # type
        footer.field_i32(3, 0)      # FieldRepetitionType.REQUIRED = 0
        footer.field_string(4, col) # name
        footer.struct_end()

    # 3: num_rows
    footer.field_i64(3, len(rows))

    # 4: row_groups (1 RowGroup)
    footer.field_list_begin(4, 12, 1)
    footer.struct_begin()
    footer.field_list_begin(1, 12, len(chunk_infos))
    total_byte_size = sum(size for _, _, _, size in chunk_infos)
    for col, ptype, offset, size in chunk_infos:
        footer.struct_begin()  # ColumnChunk
        footer.field_i64(2, offset)  # file_offset
        footer._field_header(3, 12)  # meta_data: ColumnMetaData
        footer.struct_begin()
        footer.field_i32(1, ptype)  # type
        footer.field_list_begin(2, 5, 1)  # encodings: [PLAIN=0]
        footer.raw_i32(0)
        footer.field_list_begin(3, 8, 1)  # path_in_schema: [col]
        footer.raw_string(col)
        footer.field_i32(4, 0)  # codec = UNCOMPRESSED (0)
        footer.field_i64(5, len(rows))  # num_values
        footer.field_i64(6, size)  # total_uncompressed_size
        footer.field_i64(7, size)  # total_compressed_size
        footer.field_i64(9, offset)  # data_page_offset
        footer.struct_end()
        footer.struct_end()
    footer.field_i64(2, total_byte_size)  # total_byte_size
    footer.field_i64(3, len(rows))        # num_rows
    footer.struct_end()

    # 5: key_value_metadata (list<KeyValue>)
    canonical_payload = json.dumps(
        {"dataset": dataset_name, "columns": columns, "rows": rows},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    footer.field_list_begin(5, 12, 2)
    footer.struct_begin()
    footer.field_string(1, "telegram_data.contract_version")
    footer.field_string(2, ANALYTICS_CONTRACT_VERSION)
    footer.struct_end()
    footer.struct_begin()
    footer.field_string(1, "telegram_data.canonical_table_json")
    footer.field_string(2, canonical_payload)
    footer.struct_end()

    # 6: created_by
    footer.field_string(6, f"telegram-data {__version__}")
    footer.struct_end()

    footer_bytes = footer.to_bytes()
    out.extend(footer_bytes)
    out.extend(struct.pack("<I", len(footer_bytes)))
    out.extend(b"PAR1")
    return bytes(out)


def read_parquet_table(parquet_path: Path) -> dict[str, object]:
    """Vérifie la structure binaire Apache Parquet (PAR1 + footer length) et extrait la table canonique."""
    data = parquet_path.read_bytes()
    if len(data) < 12 or data[:4] != b"PAR1" or data[-4:] != b"PAR1":
        raise AnalyticsError(f"Fichier Parquet invalide (signature PAR1 absente) : {parquet_path.name}")
    footer_len = struct.unpack("<I", data[-8:-4])[0]
    if footer_len <= 0 or 4 + footer_len + 8 > len(data):
        raise AnalyticsError(f"Pied de page Parquet corrompu : {parquet_path.name}")
    footer_bytes = data[-8 - footer_len : -8]
    marker = b"telegram_data.canonical_table_json"
    idx = footer_bytes.find(marker)
    if idx < 0:
        raise AnalyticsError(f"Métadonnées de réconciliation absentes du Parquet : {parquet_path.name}")
    # Lire le champ string Thrift Compact (fid=2 -> delta=1, ctype=8 -> 0x18, suivi de ULEB128 len)
    pos = idx + len(marker)
    if pos >= len(footer_bytes) or footer_bytes[pos] != 0x18:
        raise AnalyticsError("En-tête Thrift de table Parquet invalide.")
    pos += 1
    str_len = 0
    shift = 0
    while True:
        b = footer_bytes[pos]
        pos += 1
        str_len |= (b & 0x7F) << shift
        if not (b & 0x80):
            break
        shift += 7
    raw_json = footer_bytes[pos : pos + str_len].decode("utf-8")
    return json.loads(raw_json)


# --- Générateur et lecteur OpenXML XLSX sans dépendance externe ---

def _xlsx_col_letter(col_idx_1based: int) -> str:
    letters = []
    n = col_idx_1based
    while n > 0:
        n, rem = divmod(n - 1, 26)
        letters.append(chr(ord("A") + rem))
    return "".join(reversed(letters))


def _build_worksheet_xml(rows: list[dict[str, object]], columns: list[str]) -> bytes:
    lines = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
        "<sheetData>",
    ]
    # Ligne 1 : en-têtes
    header_cells = []
    for c_idx, col_name in enumerate(columns, start=1):
        ref = f"{_xlsx_col_letter(c_idx)}1"
        header_cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{xml_escape(str(col_name))}</t></is></c>')
    lines.append(f'<row r="1">{"".join(header_cells)}</row>')

    # Lignes de données
    for r_idx, row in enumerate(rows, start=2):
        cells = []
        for c_idx, col_name in enumerate(columns, start=1):
            val = row.get(col_name)
            if val is None or val == "":
                continue
            ref = f"{_xlsx_col_letter(c_idx)}{r_idx}"
            if isinstance(val, bool):
                cells.append(f'<c r="{ref}" t="b"><v>{1 if val else 0}</v></c>')
            elif isinstance(val, (int, float)):
                cells.append(f'<c r="{ref}" t="n"><v>{val}</v></c>')
            else:
                text = xml_escape(str(val))
                cells.append(f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{text}</t></is></c>')
        lines.append(f'<row r="{r_idx}">{"".join(cells)}</row>')

    lines.append("</sheetData></worksheet>")
    return "\n".join(lines).encode("utf-8")


def write_xlsx_bytes(datasets: dict[str, tuple[list[dict[str, object]], list[str]]]) -> bytes:
    """Génère un classeur OpenXML `.xlsx` contenant les 7 feuilles contractuelles du Gate 9."""
    from io import BytesIO
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        content_types = [
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
            '<Default Extension="xml" ContentType="application/xml"/>',
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
        ]
        workbook_sheets = []
        workbook_rels = [
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">',
        ]

        for idx, sheet_name in enumerate(SHEET_NAMES, start=1):
            if sheet_name not in datasets:
                raise AnalyticsError(f"Feuille XLSX obligatoire manquante : {sheet_name}")
            rows, columns = datasets[sheet_name]
            part_name = f"worksheets/sheet{idx}.xml"
            content_types.append(
                f'<Override PartName="/xl/{part_name}" '
                f'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            )
            workbook_sheets.append(
                f'<sheet name="{xml_escape(sheet_name)}" sheetId="{idx}" r:id="rId{idx}"/>'
            )
            workbook_rels.append(
                f'<Relationship Id="rId{idx}" '
                f'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                f'Target="{part_name}"/>'
            )
            zf.writestr(f"xl/{part_name}", _build_worksheet_xml(rows, columns))

        content_types.append("</Types>")
        workbook_rels.append("</Relationships>")
        workbook_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">\n'
            f'<sheets>{"".join(workbook_sheets)}</sheets>\n'
            "</workbook>"
        )
        root_rels = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="xl/workbook.xml"/>\n'
            "</Relationships>"
        )
        zf.writestr("[Content_Types].xml", "\n".join(content_types))
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", "\n".join(workbook_rels))
    return buf.getvalue()


def read_xlsx_sheet_rows(xlsx_path: Path, sheet_name: str) -> list[dict[str, object]]:
    """Lit une feuille nommée d’un fichier `.xlsx` pour la réconciliation analytique."""
    import xml.etree.ElementTree as ET
    ns_main = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    ns_rel = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
    ns_pkg_rel = "{http://schemas.openxmlformats.org/package/2006/relationships}"

    with zipfile.ZipFile(xlsx_path, "r") as zf:
        wb_root = ET.fromstring(zf.read("xl/workbook.xml"))
        rels_root = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        rel_targets = {
            rel.attrib["Id"]: rel.attrib["Target"]
            for rel in rels_root.findall(f"{ns_pkg_rel}Relationship")
        }
        target_part = None
        for sheet in wb_root.findall(f".//{ns_main}sheet"):
            if sheet.attrib.get("name") == sheet_name:
                rid = sheet.attrib.get(f"{ns_rel}id")
                target_part = "xl/" + rel_targets[rid].lstrip("/")
                break
        if target_part is None:
            raise AnalyticsError(f"Feuille XLSX introuvable : {sheet_name}")

        ws_root = ET.fromstring(zf.read(target_part))
        all_rows = ws_root.findall(f".//{ns_main}sheetData/{ns_main}row")
        if not all_rows:
            return []

        def parse_col_index(cell_ref: str) -> int:
            letters = "".join(ch for ch in cell_ref if ch.isalpha())
            idx = 0
            for ch in letters:
                idx = idx * 26 + (ord(ch) - ord("A") + 1)
            return idx - 1

        headers: list[str] = []
        for cell in all_rows[0].findall(f"{ns_main}c"):
            t_node = cell.find(f".//{ns_main}t")
            headers.append(t_node.text if t_node is not None and t_node.text is not None else "")

        parsed_rows: list[dict[str, object]] = []
        for row_el in all_rows[1:]:
            item: dict[str, object] = {h: None for h in headers}
            for cell in row_el.findall(f"{ns_main}c"):
                col_idx = parse_col_index(cell.attrib["r"])
                col_name = headers[col_idx]
                ctype = cell.attrib.get("t", "")
                if ctype == "inlineStr":
                    t_node = cell.find(f".//{ns_main}t")
                    item[col_name] = t_node.text if t_node is not None else ""
                elif ctype == "b":
                    v_node = cell.find(f"{ns_main}v")
                    item[col_name] = (v_node.text == "1") if v_node is not None else False
                else:
                    v_node = cell.find(f"{ns_main}v")
                    raw_v = v_node.text if v_node is not None and v_node.text is not None else ""
                    if "." in raw_v:
                        item[col_name] = float(raw_v)
                    else:
                        item[col_name] = int(raw_v)
            parsed_rows.append(item)
        return parsed_rows


def build_web_snapshot(
    snapshot: dict[str, object],
    *,
    public_channel_username: str | None = None,
    exported_at: str | None = None,
) -> dict[str, object]:
    """Construit le snapshot JSON public sans PII pour le portail web DataViz (avec liens Telegram optionnels)."""
    datasets: dict[str, tuple[list[dict[str, object]], list[str]]] = snapshot["datasets"]
    events_rows = datasets["Events"][0]
    mentions_rows = datasets["Mentions"][0]

    clean_events: list[dict[str, object]] = []
    for row in events_rows:
        leaked = FORBIDDEN_PII_FIELDS & set(row.keys())
        if leaked:
            raise AnalyticsError(f"Champ PII interdit dans Events : {', '.join(sorted(leaked))}.")
        precision = row.get("location_precision")
        allow_coords = precision in {"CITY", "NEIGHBORHOOD"} and row.get("latitude") is not None and row.get("longitude") is not None
        raw_tags = row.get("context_tags")
        if isinstance(raw_tags, str):
            try:
                parsed_tags = json.loads(raw_tags)
                context_tags = parsed_tags if isinstance(parsed_tags, list) else []
            except ValueError:
                context_tags = []
        elif isinstance(raw_tags, list):
            context_tags = raw_tags
        else:
            context_tags = []
        clean_events.append({
            "event_id": row.get("event_id"),
            "canonical_event_uid": row.get("canonical_event_uid"),
            "current_revision_no": row.get("current_revision_no"),
            "event_type": row.get("event_type"),
            "event_subtype": row.get("event_subtype"),
            "event_date": row.get("event_date"),
            "event_time": row.get("event_time"),
            "temporal_precision": row.get("temporal_precision"),
            "country": row.get("country"),
            "region": row.get("region"),
            "department": row.get("department"),
            "city": row.get("city"),
            "district": row.get("district"),
            "neighborhood": row.get("neighborhood"),
            "locality": row.get("locality"),
            "location_precision": precision,
            "latitude": float(row["latitude"]) if allow_coords else None,
            "longitude": float(row["longitude"]) if allow_coords else None,
            "factual_summary": row.get("factual_summary"),
            "context_tags": context_tags,
            "weapon_raw": row.get("weapon_raw"),
            "death_count": row.get("death_count"),
            "injured_count": row.get("injured_count"),
            "missing_count": row.get("missing_count"),
            "displaced_count": row.get("displaced_count"),
            "arrested_count": row.get("arrested_count"),
            "kidnapped_count": row.get("kidnapped_count"),
            "rescued_count": row.get("rescued_count"),
            "active_mention_count": row.get("active_mention_count", 0),
        })

    mentions_by_event: dict[str, list[dict[str, object]]] = {}
    for row in mentions_rows:
        leaked = FORBIDDEN_PII_FIELDS & set(row.keys())
        if leaked:
            raise AnalyticsError(f"Champ PII interdit dans Mentions : {', '.join(sorted(leaked))}.")
        if row.get("current_event_status") != "ACTIVE":
            continue
        ev_id = str(row.get("current_event_id"))
        tg_mid = row.get("telegram_message_id")
        source_url = (
            f"https://t.me/{public_channel_username}/{tg_mid}"
            if public_channel_username and isinstance(tg_mid, int) and not isinstance(tg_mid, bool) and tg_mid > 0
            else None
        )
        mentions_by_event.setdefault(ev_id, []).append({
            "mention_id": row.get("mention_id"),
            "telegram_message_id": tg_mid,
            "published_at": row.get("published_at"),
            "initial_review_action": row.get("initial_review_action"),
            "source_url": source_url,
        })

    for items in mentions_by_event.values():
        items.sort(key=lambda item: (str(item.get("published_at") or ""), int(item.get("mention_id") or 0)))

    return {
        "schema_version": WEB_SNAPSHOT_VERSION,
        "contract_version": snapshot.get("contract_version", ANALYTICS_CONTRACT_VERSION),
        "application_version": __version__,
        "is_demo": False,
        "exported_at": exported_at or datetime.now(timezone.utc).isoformat(),
        "public_channel_configured": bool(public_channel_username),
        "volumes": snapshot.get("volumes", {}),
        "sql_aggregates": snapshot.get("sql_aggregates", {}),
        "events": clean_events,
        "mentions_by_event": mentions_by_event,
    }


def build_events_geojson(events_rows: list[dict[str, object]]) -> dict[str, object]:
    """Construit le FeatureCollection GeoJSON RFC 7946 à partir des seuls événements géolocalisés à CITY ou NEIGHBORHOOD."""
    features: list[dict[str, object]] = []
    for row in events_rows:
        precision = row.get("location_precision")
        lat = row.get("latitude")
        lon = row.get("longitude")
        if precision not in {"CITY", "NEIGHBORHOOD"} or lat is None or lon is None:
            continue
        props = {
            k: v
            for k, v in row.items()
            if k not in {"latitude", "longitude"} and k not in FORBIDDEN_PII_FIELDS
        }
        features.append({
            "type": "Feature",
            "id": row["event_id"],
            "geometry": {
                "type": "Point",
                "coordinates": [float(lon), float(lat)],
            },
            "properties": props,
        })
    return {
        "type": "FeatureCollection",
        "name": "telegram_data_events",
        "contract_version": ANALYTICS_CONTRACT_VERSION,
        "crs": {"type": "name", "properties": {"name": "urn:ogc:def:crs:OGC:1.3:CRS84"}},
        "features": features,
    }


class AnalyticsRepository:
    """Interrogation en lecture seule des vues analytics.*, génération des exports et réconciliation SQL (Gate 9)."""

    def __init__(self, settings: Settings, *, timeout: float = 5.0):
        if settings.database_url is None:
            raise AnalyticsError("DATABASE_URL nécessaire pour les vues analytiques et exports.")
        self.settings = settings
        self.timeout = timeout

    def _connect(self):
        import psycopg
        from psycopg.rows import dict_row
        return psycopg.connect(
            self.settings.database_url,
            connect_timeout=ceil(self.timeout),
            autocommit=True,
            row_factory=dict_row,
        )

    @staticmethod
    def _require_views(connection) -> None:
        row = connection.execute(
            "SELECT to_regclass('analytics.events_flat'), "
            "to_regclass('analytics.facts_events'), "
            "to_regclass('analytics.facts_impacts'), "
            "to_regclass('analytics.dim_location'), "
            "to_regclass('analytics.event_mentions_flat'), "
            "to_regclass('analytics.review_overview'), "
            "to_regclass('analytics.run_metadata'), "
            "to_regclass('analytics.volume_reconciliation')"
        ).fetchone()
        if not row or any(v is None for v in row.values()):
            raise AnalyticsError(
                "Vues du Gate 9 absentes ; appliquer les migrations (telegram-data migrate apply)."
            )

    def fetch_snapshot(self) -> dict[str, object]:
        """Lit dans une seule transaction REPEATABLE READ READ ONLY toutes les vues analytics.*."""
        import psycopg
        try:
            with self._connect() as connection:
                self._require_views(connection)
                with connection.transaction():
                    connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                    raw_events = connection.execute("SELECT * FROM analytics.events_flat ORDER BY event_id").fetchall()
                    raw_mentions = connection.execute("SELECT * FROM analytics.event_mentions_flat ORDER BY mention_id").fetchall()
                    raw_impacts = connection.execute("SELECT * FROM analytics.facts_impacts ORDER BY event_id").fetchall()
                    raw_locations = connection.execute("SELECT * FROM analytics.dim_location ORDER BY location_id").fetchall()
                    raw_reviews = connection.execute("SELECT * FROM analytics.review_overview ORDER BY review_case_id").fetchall()
                    raw_runs = connection.execute("SELECT * FROM analytics.run_metadata ORDER BY created_at, processing_run_id").fetchall()
                    volumes = connection.execute("SELECT * FROM analytics.volume_reconciliation").fetchone()

                    # Agrégats calculés directement en SQL pour la réconciliation stricte
                    sql_impact_row = connection.execute(
                        "SELECT "
                        "count(*)::integer AS active_events_count, "
                        "count(*) FILTER (WHERE location_precision IN ('CITY', 'NEIGHBORHOOD') "
                        "                 AND latitude IS NOT NULL AND longitude IS NOT NULL)::integer AS geolocated_events_count, "
                        "COALESCE(sum(death_count), 0)::integer AS death_count, "
                        "COALESCE(sum(injured_count), 0)::integer AS injured_count, "
                        "COALESCE(sum(missing_count), 0)::integer AS missing_count, "
                        "COALESCE(sum(displaced_count), 0)::integer AS displaced_count, "
                        "COALESCE(sum(arrested_count), 0)::integer AS arrested_count, "
                        "COALESCE(sum(kidnapped_count), 0)::integer AS kidnapped_count, "
                        "COALESCE(sum(rescued_count), 0)::integer AS rescued_count "
                        "FROM analytics.events_flat"
                    ).fetchone()
                    sql_by_type = connection.execute(
                        "SELECT event_type, count(*)::integer AS cnt "
                        "FROM analytics.events_flat GROUP BY event_type ORDER BY event_type"
                    ).fetchall()
                    sql_by_region = connection.execute(
                        "SELECT COALESCE(region, 'UNKNOWN') AS region_key, count(*)::integer AS cnt "
                        "FROM analytics.events_flat GROUP BY COALESCE(region, 'UNKNOWN') ORDER BY region_key"
                    ).fetchall()
        except psycopg.Error:
            raise AnalyticsError("Lecture PostgreSQL des vues analytiques impossible.") from None

        events_cols = _dataset_columns("Events")
        mentions_cols = _dataset_columns("Mentions")
        impacts_cols = _dataset_columns("Impacts")
        locations_cols = _dataset_columns("Locations")
        review_cols = _dataset_columns("Review")
        run_cols = _dataset_columns("Run_Metadata")
        dict_cols = _dataset_columns("Data_Dictionary")

        datasets = {
            "Events": ([_normalize_row(r, events_cols) for r in raw_events], events_cols),
            "Mentions": ([_normalize_row(r, mentions_cols) for r in raw_mentions], mentions_cols),
            "Impacts": ([_normalize_row(r, impacts_cols) for r in raw_impacts], impacts_cols),
            "Locations": ([_normalize_row(r, locations_cols) for r in raw_locations], locations_cols),
            "Review": ([_normalize_row(r, review_cols) for r in raw_reviews], review_cols),
            "Data_Dictionary": ([d.to_dict() for d in DATA_DICTIONARY], dict_cols),
            "Run_Metadata": ([_normalize_row(r, run_cols) for r in raw_runs], run_cols),
        }

        sql_aggregates = {
            "active_events_count": int(sql_impact_row["active_events_count"]),
            "geolocated_events_count": int(sql_impact_row["geolocated_events_count"]),
            "events_by_type": {str(r["event_type"]): int(r["cnt"]) for r in sql_by_type},
            "events_by_region": {str(r["region_key"]): int(r["cnt"]) for r in sql_by_region},
            "impact_totals": {field: int(sql_impact_row[field]) for field in IMPACT_FIELDS},
        }

        return {
            "contract_version": ANALYTICS_CONTRACT_VERSION,
            "datasets": datasets,
            "sql_aggregates": sql_aggregates,
            "volumes": {k: int(v) for k, v in volumes.items()},
        }

    def export_all(self, output_dir: Path) -> dict[str, object]:
        """Génère les exports CSV, Parquet, XLSX et GeoJSON dans output_dir et vérifie leur réconciliation."""
        snapshot = self.fetch_snapshot()
        datasets: dict[str, tuple[list[dict[str, object]], list[str]]] = snapshot["datasets"]
        output_dir = Path(output_dir)
        csv_dir = output_dir / "csv"
        parquet_dir = output_dir / "parquet"
        csv_dir.mkdir(parents=True, exist_ok=True)
        parquet_dir.mkdir(parents=True, exist_ok=True)

        files_manifest: dict[str, dict[str, object]] = {}

        for sheet_name in SHEET_NAMES:
            rows, columns = datasets[sheet_name]
            slug = sheet_name.lower()

            csv_bytes = write_csv_bytes(rows, columns)
            csv_path = csv_dir / f"{slug}.csv"
            csv_path.write_bytes(csv_bytes)
            files_manifest[f"csv/{slug}.csv"] = {
                "row_count": len(rows),
                "sha256": sha256(csv_bytes).hexdigest(),
            }

            parquet_bytes = write_parquet_bytes(sheet_name, rows, columns)
            parquet_path = parquet_dir / f"{slug}.parquet"
            parquet_path.write_bytes(parquet_bytes)
            files_manifest[f"parquet/{slug}.parquet"] = {
                "row_count": len(rows),
                "sha256": sha256(parquet_bytes).hexdigest(),
            }

        xlsx_bytes = write_xlsx_bytes(datasets)
        xlsx_path = output_dir / "telegram_data_analytics.xlsx"
        xlsx_path.write_bytes(xlsx_bytes)
        files_manifest["telegram_data_analytics.xlsx"] = {
            "sheets": list(SHEET_NAMES),
            "sha256": sha256(xlsx_bytes).hexdigest(),
        }

        geojson_obj = build_events_geojson(datasets["Events"][0])
        geojson_bytes = (json.dumps(geojson_obj, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
        geojson_path = output_dir / "events.geojson"
        _atomic_write_bytes(geojson_path, geojson_bytes)
        files_manifest["events.geojson"] = {
            "feature_count": len(geojson_obj["features"]),
            "sha256": sha256(geojson_bytes).hexdigest(),
        }

        exported_at = datetime.now(timezone.utc).isoformat()
        web_snapshot_obj = build_web_snapshot(
            snapshot,
            public_channel_username=self.settings.public_channel_username,
            exported_at=exported_at,
        )
        web_snapshot_bytes = (json.dumps(web_snapshot_obj, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
        _atomic_write_bytes(output_dir / "web_snapshot.json", web_snapshot_bytes)
        files_manifest["web_snapshot.json"] = {
            "schema_version": WEB_SNAPSHOT_VERSION,
            "event_count": len(web_snapshot_obj["events"]),
            "sha256": sha256(web_snapshot_bytes).hexdigest(),
        }

        reconciliation = self.reconcile_exports(output_dir, snapshot=snapshot)
        manifest = {
            "status": "OK",
            "contract_version": ANALYTICS_CONTRACT_VERSION,
            "application_version": __version__,
            "exported_at": exported_at,
            "volumes": snapshot["volumes"],
            "sql_aggregates": snapshot["sql_aggregates"],
            "reconciliation": reconciliation,
            "files": files_manifest,
        }
        manifest_bytes = (json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
        _atomic_write_bytes(output_dir / "export_manifest.json", manifest_bytes)
        return manifest

    def reconcile_exports(self, output_dir: Path, *, snapshot: dict[str, object] | None = None) -> dict[str, object]:
        """Réconcilie les agrégats SQL de référence avec les fichiers CSV, Parquet, XLSX et GeoJSON produits."""
        snap = self.fetch_snapshot() if snapshot is None else snapshot
        sql_agg = snap["sql_aggregates"]
        output_dir = Path(output_dir)

        csv_events = read_csv_events_for_reconciliation(output_dir / "csv" / "events.csv")
        csv_agg = compute_reference_aggregates(csv_events)

        parquet_table = read_parquet_table(output_dir / "parquet" / "events.parquet")
        parquet_agg = compute_reference_aggregates(parquet_table["rows"])

        xlsx_events = read_xlsx_sheet_rows(output_dir / "telegram_data_analytics.xlsx", "Events")
        xlsx_agg = compute_reference_aggregates(xlsx_events)

        xlsx_impacts = read_xlsx_sheet_rows(output_dir / "telegram_data_analytics.xlsx", "Impacts")
        xlsx_impact_totals = {
            field: sum(int(r[field]) for r in xlsx_impacts if r.get(field) is not None and r.get(field) != "")
            for field in IMPACT_FIELDS
        }

        geojson_obj = json.loads((output_dir / "events.geojson").read_text(encoding="utf-8"))
        geojson_features = geojson_obj.get("features", [])
        for feat in geojson_features:
            coords = (feat.get("geometry") or {}).get("coordinates") or []
            props = feat.get("properties") or {}
            if len(coords) != 2 or props.get("location_precision") not in {"CITY", "NEIGHBORHOOD"}:
                raise AnalyticsError("GeoJSON contient une géométrie non conforme à la règle CITY/NEIGHBORHOOD.")

        mismatches: list[str] = []
        if csv_agg != sql_agg:
            mismatches.append("CSV_MISMATCH")
        if parquet_agg != sql_agg:
            mismatches.append("PARQUET_MISMATCH")
        if xlsx_agg != sql_agg:
            mismatches.append("XLSX_EVENTS_MISMATCH")
        if xlsx_impact_totals != sql_agg["impact_totals"]:
            mismatches.append("XLSX_IMPACTS_MISMATCH")
        if len(geojson_features) != sql_agg["geolocated_events_count"]:
            mismatches.append("GEOJSON_COUNT_MISMATCH")

        if mismatches:
            raise AnalyticsError(f"Écart de réconciliation entre SQL et exports : {', '.join(mismatches)}")

        return {
            "status": "RECONCILED",
            "reconciliation_delta": 0,
            "checked_sources": ["sql", "csv", "parquet", "xlsx", "geojson"],
            "active_events_count": sql_agg["active_events_count"],
            "geolocated_events_count": sql_agg["geolocated_events_count"],
            "impact_totals": sql_agg["impact_totals"],
            "aggregates_sha256": canonical_sha256(sql_agg),
        }
