"""Fournisseur d’extraction Ollama, contrat JSON strict, découpage long, preuves et évaluation (Gate 5)."""

from __future__ import annotations

from bisect import bisect_left
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from importlib.resources import files
import json
import math
from pathlib import Path
import re
from time import perf_counter
import unicodedata
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener

from telegram_data.ingestion import normalize_text
from telegram_data.jobs import JobQueue, ProcessingRunSpec
from telegram_data.settings import Settings


PROMPT_VERSION = "extract-v3"
SCHEMA_VERSION = "event-candidate-v1"

LOCATION_FIELDS = (
    "country_raw",
    "region_raw",
    "city_raw",
    "district_raw",
    "neighborhood_raw",
    "locality_raw",
)

IMPACT_FIELDS = (
    "death_count",
    "injured_count",
    "missing_count",
    "displaced_count",
    "arrested_count",
    "kidnapped_count",
    "rescued_count",
)

EVENT_FIELDS = (
    "event_type",
    "event_subtype",
    "event_date_raw",
    "event_time_raw",
    "location",
    "impact",
    "context_tags",
    "weapon_raw",
    "factual_summary",
    "evidence",
)

ALLOWED_EVIDENCE_FIELDS = frozenset(
    {"event_type", "event_subtype", "event_date_raw", "event_time_raw", "weapon_raw", "context_tags"}
    | {f"location.{k}" for k in LOCATION_FIELDS}
    | {f"impact.{k}" for k in IMPACT_FIELDS}
)


class ExtractionError(ValueError):
    """Erreur d’extraction ou de validation du contrat IA."""

    def __init__(self, message: str, *, error_code: str = "EXTRACTION_ERROR", retryable: bool = True):
        super().__init__(message)
        self.error_code = error_code
        self.retryable = retryable


@dataclass(frozen=True)
class TextChunk:
    source_message_id: int
    chunk_index: int
    start_offset: int
    end_offset: int
    text: str
    clean_text_hash: str
    chunk_hash: str


@dataclass(frozen=True)
class ExtractionResult:
    message_id: str
    is_relevant: bool
    candidates: list[dict]
    raw_output: dict
    model_id: str
    model_digest: str | None
    prompt_version: str
    schema_version: str
    chunk_count: int
    latency_ms: int


def load_taxonomy() -> dict:
    try:
        raw_bytes = files("telegram_data").joinpath("taxonomy/v3.json").read_bytes()
        taxonomy = json.loads(raw_bytes.decode("utf-8"))
    except (OSError, UnicodeError, ValueError) as error:
        raise ExtractionError(
            "Taxonomie V3 embarquée inaccessible.",
            error_code="TAXONOMY_LOAD_ERROR",
            retryable=False,
        ) from error
    return taxonomy


def build_extraction_json_schema(taxonomy: dict | None = None) -> dict:
    tax = load_taxonomy() if taxonomy is None else taxonomy
    event_types = sorted(tax["event_types"].keys())
    all_subtypes = sorted({sub for subs in tax["event_types"].values() for sub in subs})
    context_tags = sorted(tax["context_tags"])
    evidence_fields = sorted(ALLOWED_EVIDENCE_FIELDS)

    return {
        "type": "object",
        "properties": {
            "message_id": {"type": "string"},
            "is_relevant": {"type": "boolean"},
            "events": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "event_type": {"type": "string", "enum": event_types},
                        "event_subtype": {"type": ["string", "null"], "enum": all_subtypes + [None]},
                        "event_date_raw": {"type": ["string", "null"]},
                        "event_time_raw": {"type": ["string", "null"]},
                        "location": {
                            "type": "object",
                            "properties": {k: {"type": ["string", "null"]} for k in LOCATION_FIELDS},
                            "required": list(LOCATION_FIELDS),
                            "additionalProperties": False,
                        },
                        "impact": {
                            "type": "object",
                            "properties": {
                                k: {"type": ["integer", "null"], "minimum": 0}
                                for k in IMPACT_FIELDS
                            },
                            "required": list(IMPACT_FIELDS),
                            "additionalProperties": False,
                        },
                        "context_tags": {
                            "type": "array",
                            "items": {"type": "string", "enum": context_tags},
                        },
                        "weapon_raw": {"type": ["string", "null"]},
                        "factual_summary": {"type": "string"},
                        "evidence": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "field": {"type": "string", "enum": evidence_fields},
                                    "quote": {"type": "string"},
                                },
                                "required": ["field", "quote"],
                                "additionalProperties": False,
                            },
                        },
                    },
                    "required": list(EVENT_FIELDS),
                    "additionalProperties": False,
                },
            },
        },
        "required": ["message_id", "is_relevant", "events"],
        "additionalProperties": False,
    }


def build_extraction_system_prompt(taxonomy: dict | None = None) -> str:
    tax = load_taxonomy() if taxonomy is None else taxonomy
    taxonomy_lines = [
        f"- {etype}: {', '.join(subtypes)}"
        for etype, subtypes in tax["event_types"].items()
    ]
    tags_line = ", ".join(tax["context_tags"])
    return (
        "Tu es un extracteur factuel d’événements de sécurité publique à partir de publications Telegram.\n"
        "RÈGLES STRICTES :\n"
        "1. Extrais uniquement les faits de sécurité publique explicitement rapportés dans le texte fourni "
        "(crimes, vols ou escroqueries — y compris un témoignage à la 1re personne d’une victime ou 'publié tel que reçu' "
        "disant 'on m’a volé', 'j’ai été kidnappé/enlevé' ou décrivant sa détention/extorsion par des hommes en tenue —, "
        "agressions, viols, maltraitances ou violences domestiques, conflits armés, troubles civils avec violence ou blocage, "
        "opérations de sécurité, accidents y compris impliquant une personnalité publique, catastrophes telles que les "
        "inondations ou éboulements de terrain [DISASTER / LANDSLIDE], disparitions ['porté disparu' -> DISAPPEARANCE / MISSING_PERSON] "
        "ou personnes retrouvées après disparition, et incidents graves de sécurité publique [OTHER_PUBLIC_SAFETY / OTHER] "
        "comme les coupures/absences d’électricité ['dans le noir', 'sans électricité'], produits périmés déversés ou "
        "intoxications alimentaires graves).\n"
        "2. Si le message ne décrit aucun fait admissible (salutation, publicité, opinion générale, grève salariale "
        "sans violence, message vide), retourne is_relevant=false et events=[].\n"
        "3. Si le message décrit plusieurs faits distincts, crée un élément dans events par fait distinct.\n"
        "4. Taxonomie V3 autorisée (event_type -> event_subtype compatibles) :\n"
        + "\n".join(taxonomy_lines)
        + "\n5. Tags contextuels autorisés (context_tags) : "
        + tags_line
        + ". Utilise context_tags=[] sauf si un tag est explicitement justifié par un mot du texte, et n’écris JAMAIS un code anglais "
        "(comme 'DOMESTIC') dans quote.\n"
        "6. N’invente et ne déduis JAMAIS de pays, de région, de date, d’heure, d’arme ou de bilan humain :\n"
        "   - Si seule une ville est écrite dans le texte (ex. 'à Yaoundé', 'à Douala', 'à Bafoussam') sans que "
        "le mot du pays ou de la région apparaisse dans le texte, laisse country_raw=null et region_raw=null "
        "et renseigne uniquement city_raw.\n"
        "   - Tout compteur d’impact non mentionné dans le texte DOIT rester null (ne jamais mettre 0 par défaut).\n"
        "7. RÈGLE CRITIQUE SUR evidence : Pour CHAQUE champ non null de l’événement "
        "(event_type, event_subtype, event_date_raw, event_time_raw, weapon_raw, chaque location.* non null, "
        "chaque impact.* non null), tu DOIS ajouter une entrée dans evidence "
        "{\"field\": \"<nom_du_champ>\", \"quote\": \"<extrait_exact>\"}.\n"
        "   - Chaque quote DOIT être un court extrait de 1 à 5 mots copié À L’IDENTIQUE depuis le TEXTE SOURCE "
        "(même orthographe, même ponctuation, sans reformuler ni résumer, et jamais un code anglais).\n"
        "   - Exemple pour le texte 'Un effondrement d’immeuble à Ville-Exemple a fait 5 blessés.' :\n"
        "     event_type='ACCIDENT', event_subtype='BUILDING', event_date_raw=null, "
        "location.city_raw='Ville-Exemple' (autres location.* à null), impact.injured_count=5 (autres impact.* à null), "
        "context_tags=[], evidence=[\n"
        "       {\"field\": \"event_type\", \"quote\": \"effondrement d’immeuble\"},\n"
        "       {\"field\": \"event_subtype\", \"quote\": \"effondrement d’immeuble\"},\n"
        "       {\"field\": \"location.city_raw\", \"quote\": \"Ville-Exemple\"},\n"
        "       {\"field\": \"impact.injured_count\", \"quote\": \"5 blessés\"}\n"
        "     ]\n"
        "8. Réponds exclusivement avec l’objet JSON conforme au schéma."
    )


def build_extraction_user_prompt(
    message_id: str | int,
    clean_text: str,
    *,
    published_at: datetime | str | None = None,
    chunk_index: int = 0,
    total_chunks: int = 1,
) -> str:
    pub_info = ""
    if published_at is not None:
        pub_str = published_at.isoformat() if isinstance(published_at, datetime) else str(published_at)
        pub_info = f"\nDate de publication (repère externe, ne pas recopier comme event_date_raw) : {pub_str}"
    chunk_info = f"\nSegment : {chunk_index + 1}/{total_chunks}" if total_chunks > 1 else ""
    return (
        f"message_id : {message_id}{pub_info}{chunk_info}\n"
        f"--- TEXTE SOURCE ---\n{clean_text}\n--- FIN TEXTE SOURCE ---"
    )


def chunk_clean_text(
    clean_text: str,
    *,
    source_message_id: int = 1,
    max_chunk_chars: int = 2400,
    overlap_chars: int = 240,
) -> list[TextChunk]:
    """Découpe non destructivement les messages longs aux frontières de paragraphes/phrases."""
    if max_chunk_chars <= 0:
        raise ExtractionError("max_chunk_chars doit être strictement positif.", retryable=False)
    if overlap_chars < 0 or overlap_chars >= max_chunk_chars:
        raise ExtractionError("overlap_chars doit être compris entre 0 et max_chunk_chars exclu.", retryable=False)

    clean_hash = sha256(clean_text.encode("utf-8")).hexdigest()
    total_len = len(clean_text)
    if total_len <= max_chunk_chars:
        return [
            TextChunk(
                source_message_id=source_message_id,
                chunk_index=0,
                start_offset=0,
                end_offset=total_len,
                text=clean_text,
                clean_text_hash=clean_hash,
                chunk_hash=clean_hash,
            )
        ]

    chunks: list[TextChunk] = []
    start = 0
    chunk_index = 0
    min_advance = max(1, max_chunk_chars - overlap_chars)

    while start < total_len:
        target_end = min(total_len, start + max_chunk_chars)
        if target_end < total_len:
            end = _find_split_boundary(clean_text, start + max_chunk_chars // 2, target_end)
        else:
            end = total_len
        if end <= start:
            end = target_end

        segment = clean_text[start:end]
        chunks.append(
            TextChunk(
                source_message_id=source_message_id,
                chunk_index=chunk_index,
                start_offset=start,
                end_offset=end,
                text=segment,
                clean_text_hash=clean_hash,
                chunk_hash=sha256(segment.encode("utf-8")).hexdigest(),
            )
        )
        if end >= total_len:
            break
        chunk_index += 1
        raw_next_start = max(start + min_advance, end - overlap_chars)
        next_start = _find_forward_boundary(clean_text, raw_next_start, end)
        start = next_start if next_start < end else raw_next_start

    return chunks


def _find_split_boundary(text: str, min_pos: int, max_pos: int) -> int:
    window = text[min_pos:max_pos]
    for separator in ("\n\n", "\n", ". ", "! ", "? ", "; ", " "):
        idx = window.rfind(separator)
        if idx != -1:
            return min_pos + idx + len(separator)
    return max_pos


def _find_forward_boundary(text: str, min_pos: int, max_pos: int) -> int:
    window = text[min_pos:max_pos]
    for separator in ("\n\n", "\n", ". ", " "):
        idx = window.find(separator)
        if idx != -1 and min_pos + idx + len(separator) < max_pos:
            return min_pos + idx + len(separator)
    return min_pos


def _fold_with_index_map(text: str) -> tuple[str, list[int]]:
    folded_chars: list[str] = []
    index_map: list[int] = []
    for idx, ch in enumerate(text):
        decomp = unicodedata.normalize("NFKD", ch)
        base = "".join(c for c in decomp if not unicodedata.combining(c)).lower()
        for out_ch in base:
            folded_chars.append(out_ch)
            index_map.append(idx)
    return "".join(folded_chars), index_map


def locate_quote_offsets(
    full_clean_text: str,
    quote: str,
    *,
    chunk_start: int = 0,
    chunk_end: int | None = None,
) -> tuple[int, int]:
    """Localise une citation dans clean_text et retourne ses offsets Unicode [start, end)."""
    if not isinstance(quote, str) or not quote.strip():
        raise ExtractionError(
            "Citation de preuve vide ou non textuelle.",
            error_code="EMPTY_EVIDENCE_QUOTE",
        )
    cleaned_quote = normalize_text(quote.strip())
    window_end = len(full_clean_text) if chunk_end is None else chunk_end

    # 1. Recherche exacte dans la fenêtre du chunk puis sur tout le texte
    idx = full_clean_text.find(cleaned_quote, chunk_start, window_end)
    if idx == -1:
        idx = full_clean_text.find(cleaned_quote)

    # 2. Recherche insensible à la casse (pour absorber une majuscule initiale du LLM)
    if idx == -1:
        lower_text = full_clean_text.lower()
        lower_quote = cleaned_quote.lower()
        if len(lower_text) == len(full_clean_text) and len(lower_quote) == len(cleaned_quote):
            idx = lower_text.find(lower_quote, chunk_start, window_end)
            if idx == -1:
                idx = lower_text.find(lower_quote)

    if idx != -1:
        return idx, idx + len(cleaned_quote)

    # 3. Tolérance aux variantes d’espaces/apostrophes autour de la ponctuation (ex. 'torturée, maltraitée' vs 'torturée,maltraitée')
    raw_tokens = [tok for tok in re.split(r"[\s,;:’'\"]+", cleaned_quote) if tok]
    if raw_tokens:
        tokens = [re.escape(tok) for tok in raw_tokens]
        pattern = re.compile(r"[\s,;:’'\"]+".join(tokens), re.IGNORECASE)
        match = pattern.search(full_clean_text, chunk_start, window_end) or pattern.search(full_clean_text)
        if match is not None and match.start() < match.end():
            return match.start(), match.end()
        # 4. Tolérance aux caractères de censure intra-mot (ex. 'MO•RTS' vs 'morts') uniquement si présents dans la source
        if ("•" in full_clean_text or "*" in full_clean_text) and len(cleaned_quote) >= 3:
            censored_tokens = [r"[•*]?".join(re.escape(ch) for ch in tok) for tok in raw_tokens]
            c_pattern = re.compile(r"[\s,;:’'\"]+".join(censored_tokens), re.IGNORECASE)
            c_match = c_pattern.search(full_clean_text, chunk_start, window_end) or c_pattern.search(full_clean_text)
            if c_match is not None and c_match.start() < c_match.end():
                return c_match.start(), c_match.end()

    # 5. Repli tolérant aux accents, tirets et ponctuation, recalé sur les offsets exacts de full_clean_text
    sep_re = r"[\s\-–—−,;:’'\"()\[\].!?/]+"
    folded_quote, _ = _fold_with_index_map(cleaned_quote)
    folded_tokens = [tok for tok in re.split(sep_re, folded_quote) if tok]
    if folded_tokens:
        folded_text, index_map = _fold_with_index_map(full_clean_text)
        f_start = bisect_left(index_map, chunk_start)
        f_end = bisect_left(index_map, window_end)
        f_pattern = re.compile(sep_re.join(re.escape(tok) for tok in folded_tokens))
        f_match = f_pattern.search(folded_text, f_start, f_end) or f_pattern.search(folded_text)
        if f_match is not None and f_match.start() < f_match.end():
            orig_start = index_map[f_match.start()]
            orig_end = index_map[f_match.end() - 1] + 1
            while orig_end < len(full_clean_text) and unicodedata.combining(full_clean_text[orig_end]):
                orig_end += 1
            return orig_start, orig_end

        # 6. Repli par ancres ordonnées (>= 3 mots normalisés de >= 4 car. dans une fenêtre bornée)
        anchors = re.findall(r"[a-z0-9]{4,}", folded_quote)
        if len(anchors) >= 3:
            max_span = max(len(quote) * 2, 160)
            first_re = re.compile(rf"(?<![a-z0-9]){re.escape(anchors[0])}(?![a-z0-9])")
            rest_res = [re.compile(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])") for w in anchors[1:]]

            def _find_anchor_span(start_pos: int, end_pos: int) -> tuple[int, int] | None:
                for first_m in first_re.finditer(folded_text, start_pos, end_pos):
                    span_start = first_m.start()
                    cursor = first_m.end()
                    limit = min(end_pos, span_start + max_span)
                    for pat in rest_res:
                        m = pat.search(folded_text, cursor, limit)
                        if m is None:
                            break
                        cursor = m.end()
                    else:
                        if span_start < cursor:
                            return span_start, cursor
                return None

            a_span = _find_anchor_span(f_start, f_end) or _find_anchor_span(0, len(folded_text))
            if a_span is not None:
                orig_start = index_map[a_span[0]]
                orig_end = index_map[a_span[1] - 1] + 1
                while orig_end < len(full_clean_text) and unicodedata.combining(full_clean_text[orig_end]):
                    orig_end += 1
                return orig_start, orig_end

    # Déterministe (temperature=0, seed=42) : inutile de réessayer 3× une citation absente.
    raise ExtractionError(
        "Citation absente du texte nettoyé source.",
        error_code="FABRICATED_EVIDENCE_QUOTE",
        retryable=False,
    )


def validate_and_enrich_event_candidate(
    event: object,
    full_clean_text: str,
    taxonomy: dict,
    *,
    chunk_start: int = 0,
    chunk_end: int | None = None,
) -> dict:
    """Valide un candidat selon la spécification V4.4 §7 et enrichit ses preuves avec [start_offset, end_offset)."""
    if not isinstance(event, dict) or set(event.keys()) != set(EVENT_FIELDS):
        raise ExtractionError(
            "Champs d’EventCandidate non conformes au schéma.",
            error_code="INVALID_CANDIDATE_SCHEMA",
        )

    event_type = event.get("event_type")
    if not isinstance(event_type, str) or event_type not in taxonomy["event_types"]:
        raise ExtractionError(
            f"Type d’événement hors taxonomie V3 : {event_type!r}.",
            error_code="INVALID_EVENT_TYPE",
        )

    allowed_subtypes = taxonomy["event_types"][event_type]
    event_subtype = event.get("event_subtype")
    if event_subtype is not None and (not isinstance(event_subtype, str) or event_subtype not in allowed_subtypes):
        raise ExtractionError(
            f"Sous-type {event_subtype!r} incompatible avec {event_type}.",
            error_code="INCOMPATIBLE_EVENT_SUBTYPE",
        )

    required_evidence_fields: set[str] = set()

    cleaned_scalars: dict[str, str | None] = {}
    for scalar_field in ("event_date_raw", "event_time_raw", "weapon_raw"):
        val = event.get(scalar_field)
        if val is not None:
            if not isinstance(val, str) or not val.strip():
                raise ExtractionError(
                    f"Champ {scalar_field} doit être une chaîne non vide ou null.",
                    error_code="INVALID_SCALAR_FIELD",
                )
            cleaned_scalars[scalar_field] = normalize_text(val.strip())
            required_evidence_fields.add(scalar_field)
        else:
            cleaned_scalars[scalar_field] = None

    raw_location = event.get("location")
    if not isinstance(raw_location, dict) or set(raw_location.keys()) != set(LOCATION_FIELDS):
        raise ExtractionError(
            "Objet location non conforme au schéma.",
            error_code="INVALID_LOCATION_SCHEMA",
        )
    cleaned_location: dict[str, str | None] = {}
    for loc_key in LOCATION_FIELDS:
        val = raw_location.get(loc_key)
        if val is not None:
            if not isinstance(val, str) or not val.strip():
                raise ExtractionError(
                    f"Champ location.{loc_key} doit être une chaîne non vide ou null.",
                    error_code="INVALID_LOCATION_VALUE",
                )
            cleaned_location[loc_key] = normalize_text(val.strip())
            required_evidence_fields.add(f"location.{loc_key}")
        else:
            cleaned_location[loc_key] = None

    raw_impact = event.get("impact")
    if not isinstance(raw_impact, dict) or set(raw_impact.keys()) != set(IMPACT_FIELDS):
        raise ExtractionError(
            "Objet impact non conforme au schéma.",
            error_code="INVALID_IMPACT_SCHEMA",
        )
    cleaned_impact: dict[str, int | None] = {}
    for imp_key in IMPACT_FIELDS:
        val = raw_impact.get(imp_key)
        if val is not None:
            if type(val) is not int or val < 0:
                raise ExtractionError(
                    f"Champ impact.{imp_key} doit être un entier positif ou nul, ou null.",
                    error_code="INVALID_IMPACT_VALUE",
                )
            cleaned_impact[imp_key] = val
            required_evidence_fields.add(f"impact.{imp_key}")
        else:
            cleaned_impact[imp_key] = None

    raw_tags = event.get("context_tags")
    if not isinstance(raw_tags, list):
        raise ExtractionError("context_tags doit être une liste.", error_code="INVALID_CONTEXT_TAGS")
    cleaned_tags: list[str] = []
    for tag in raw_tags:
        if not isinstance(tag, str) or tag not in taxonomy["context_tags"]:
            raise ExtractionError(f"Tag contextuel hors taxonomie V3 : {tag!r}.", error_code="INVALID_CONTEXT_TAGS")
        if tag != "UNKNOWN_CONTEXT" and tag not in cleaned_tags:
            cleaned_tags.append(tag)

    factual_summary = event.get("factual_summary")
    if not isinstance(factual_summary, str) or not factual_summary.strip():
        raise ExtractionError("factual_summary absent ou vide.", error_code="MISSING_FACTUAL_SUMMARY")

    raw_evidence = event.get("evidence")
    if not isinstance(raw_evidence, list) or not raw_evidence:
        raise ExtractionError("Liste evidence absente ou vide.", error_code="MISSING_EVIDENCE")

    enriched_evidence: list[dict] = []
    seen_evidence: set[tuple[str, int, int]] = set()
    supported_fields: set[str] = set()
    for proof in raw_evidence:
        if not isinstance(proof, dict) or not {"field", "quote"} <= set(proof.keys()) <= {"field", "quote", "start_offset", "end_offset"}:
            raise ExtractionError("Élément evidence invalide.", error_code="INVALID_EVIDENCE_ITEM")
        field_name = proof.get("field")
        quote_raw = proof.get("quote")
        if not isinstance(field_name, str) or field_name not in ALLOWED_EVIDENCE_FIELDS:
            raise ExtractionError(f"Chemin de preuve non autorisé : {field_name!r}.", error_code="INVALID_EVIDENCE_FIELD")
        if not isinstance(quote_raw, str) or not quote_raw.strip():
            raise ExtractionError("Citation de preuve vide.", error_code="EMPTY_EVIDENCE_QUOTE")
        start_off, end_off = locate_quote_offsets(
            full_clean_text, quote_raw, chunk_start=chunk_start, chunk_end=chunk_end
        )
        exact_quote = full_clean_text[start_off:end_off]
        dedup_key = (field_name, start_off, end_off)
        if dedup_key not in seen_evidence:
            seen_evidence.add(dedup_key)
            enriched_evidence.append({
                "field": field_name,
                "quote": exact_quote,
                "start_offset": start_off,
                "end_offset": end_off,
            })
        supported_fields.add(field_name)

    if not (supported_fields & {"event_type", "event_subtype"}):
        required_evidence_fields.add("event_type")

    raw_string_candidates: dict[str, str] = {}
    for scalar_field, val in cleaned_scalars.items():
        if val is not None:
            raw_string_candidates[scalar_field] = val
    for loc_key, val in cleaned_location.items():
        if val is not None:
            raw_string_candidates[f"location.{loc_key}"] = val

    for field_name, raw_val in raw_string_candidates.items():
        if field_name not in supported_fields:
            try:
                start_off, end_off = locate_quote_offsets(
                    full_clean_text, raw_val, chunk_start=chunk_start, chunk_end=chunk_end
                )
                exact_quote = full_clean_text[start_off:end_off]
                dedup_key = (field_name, start_off, end_off)
                if dedup_key not in seen_evidence:
                    seen_evidence.add(dedup_key)
                    enriched_evidence.append({
                        "field": field_name,
                        "quote": exact_quote,
                        "start_offset": start_off,
                        "end_offset": end_off,
                    })
                supported_fields.add(field_name)
            except ExtractionError:
                pass

    missing_support = required_evidence_fields - supported_fields
    if missing_support:
        raise ExtractionError(
            "Champs renseignés sans preuve textuelle : " + ", ".join(sorted(missing_support)) + ".",
            error_code="UNSUPPORTED_CRITICAL_FIELDS",
        )

    return {
        "event_type": event_type,
        "event_subtype": event_subtype,
        "event_date_raw": cleaned_scalars["event_date_raw"],
        "event_time_raw": cleaned_scalars["event_time_raw"],
        "location": cleaned_location,
        "impact": cleaned_impact,
        "context_tags": cleaned_tags,
        "weapon_raw": cleaned_scalars["weapon_raw"],
        "factual_summary": normalize_text(factual_summary.strip()),
        "evidence": enriched_evidence,
    }


def validate_extraction_payload(
    payload: object,
    full_clean_text: str,
    *,
    expected_message_id: str | int | None = None,
    taxonomy: dict | None = None,
    chunk_start: int = 0,
    chunk_end: int | None = None,
) -> tuple[bool, list[dict]]:
    if not isinstance(payload, dict) or set(payload.keys()) != {"message_id", "is_relevant", "events"}:
        raise ExtractionError(
            "Objet racine d’extraction invalide (attendu : message_id, is_relevant, events).",
            error_code="INVALID_ROOT_SCHEMA",
        )
    msg_id = payload.get("message_id")
    if not isinstance(msg_id, str) or not msg_id.strip():
        raise ExtractionError("message_id racine absent ou non textuel.", error_code="INVALID_ROOT_MESSAGE_ID")
    if expected_message_id is not None and msg_id.strip() != str(expected_message_id):
        raise ExtractionError("message_id retourné différent du message source.", error_code="MESSAGE_ID_MISMATCH")

    is_relevant = payload.get("is_relevant")
    events = payload.get("events")
    if type(is_relevant) is not bool or not isinstance(events, list):
        raise ExtractionError("Types de is_relevant ou events invalides.", error_code="INVALID_RELEVANCE_OR_EVENTS")
    if bool(events) != is_relevant:
        raise ExtractionError(
            "Incohérence entre is_relevant et la présence d’événements dans events.",
            error_code="RELEVANCE_EVENTS_INCONSISTENT",
        )

    tax = load_taxonomy() if taxonomy is None else taxonomy
    validated_events = [
        validate_and_enrich_event_candidate(
            ev, full_clean_text, tax, chunk_start=chunk_start, chunk_end=chunk_end
        )
        for ev in events
    ]
    return is_relevant, validated_events


def repair_unproven_model_fields(
    payload: dict,
    full_clean_text: str,
    *,
    taxonomy: dict | None = None,
    chunk_start: int = 0,
    chunk_end: int | None = None,
) -> tuple[dict, list[str]]:
    """Retire les citations introuvables et les champs déduits sans preuve, et aligne un sous-type unique."""
    repaired = deepcopy(payload)
    changes: list[str] = []
    tax = load_taxonomy() if taxonomy is None else taxonomy
    subtype_parents: dict[str, list[str]] = {}
    for parent_type, subtypes in tax["event_types"].items():
        for sub in subtypes:
            subtype_parents.setdefault(sub, []).append(parent_type)

    def _raw_value_span(val: object) -> tuple[int, int] | None:
        if not isinstance(val, str) or not val.strip():
            return None
        try:
            return locate_quote_offsets(full_clean_text, val, chunk_start=chunk_start, chunk_end=chunk_end)
        except ExtractionError:
            return None

    window_end = len(full_clean_text) if chunk_end is None else chunk_end

    def _enclosing_line_quote(span_start: int, span_end: int) -> str:
        line_start = full_clean_text.rfind("\n", chunk_start, span_start)
        line_start = chunk_start if line_start == -1 else line_start + 1
        line_end = full_clean_text.find("\n", span_end, window_end)
        line_end = window_end if line_end == -1 else line_end
        lo = max(line_start, span_start - 80)
        hi = min(line_end, span_end + 80)
        snippet = full_clean_text[lo:hi].strip()
        return snippet if snippet else full_clean_text[span_start:span_end]

    taxonomy_codes = {k.upper() for k in tax["event_types"].keys()} | {
        sub.upper() for subs in tax["event_types"].values() for sub in subs
    }
    folded_text_cache: tuple[str, list[int]] | None = None

    def _find_shared_word_span(rejected_quote: str) -> tuple[int, int] | None:
        nonlocal folded_text_cache
        folded_q, _ = _fold_with_index_map(rejected_quote)
        words = sorted(set(re.findall(r"[a-z0-9]{5,}", folded_q)), key=len, reverse=True)
        if not words:
            return None
        if folded_text_cache is None:
            folded_text_cache = _fold_with_index_map(full_clean_text)
        f_text, idx_map = folded_text_cache
        f_start = bisect_left(idx_map, chunk_start)
        f_end = bisect_left(idx_map, window_end)
        for word in words:
            pat = re.compile(rf"(?<![a-z0-9]){re.escape(word)}(?![a-z0-9])")
            m = pat.search(f_text, f_start, f_end) or pat.search(f_text)
            if m is not None:
                o_start = idx_map[m.start()]
                o_end = idx_map[m.end() - 1] + 1
                while o_end < len(full_clean_text) and unicodedata.combining(full_clean_text[o_end]):
                    o_end += 1
                return o_start, o_end
        return None

    for index, event in enumerate(repaired.get("events", [])):
        if not isinstance(event, dict) or not isinstance(event.get("evidence"), list):
            continue
        kept = []
        verified_spans: list[tuple[int, int]] = []
        rejected_event_quotes: list[str] = []
        for proof in event["evidence"]:
            if not isinstance(proof, dict) or not isinstance(proof.get("quote"), str):
                kept.append(proof)
                continue
            try:
                span = locate_quote_offsets(full_clean_text, proof["quote"], chunk_start=chunk_start, chunk_end=chunk_end)
            except ExtractionError as error:
                if error.error_code == "FABRICATED_EVIDENCE_QUOTE":
                    if proof.get("field") in {"event_type", "event_subtype"}:
                        rejected_event_quotes.append(proof["quote"])
                    changes.append(f"events[{index}].evidence.{proof.get('field')}:quote_absente")
                    continue
                raise
            verified_spans.append(span)
            kept.append(proof)
        event["evidence"] = kept
        supported = {proof["field"] for proof in kept if isinstance(proof, dict) and isinstance(proof.get("field"), str)}

        impact = event.get("impact")
        if isinstance(impact, dict):
            for field in IMPACT_FIELDS:
                if impact.get(field) is not None and f"impact.{field}" not in supported:
                    impact[field] = None
                    changes.append(f"events[{index}].impact.{field}:preuve_absente")

        for scalar_field in ("event_date_raw", "event_time_raw", "weapon_raw"):
            if event.get(scalar_field) is not None and scalar_field not in supported:
                span = _raw_value_span(event[scalar_field])
                if span is None:
                    event[scalar_field] = None
                    changes.append(f"events[{index}].{scalar_field}:preuve_absente")
                else:
                    verified_spans.append(span)

        location = event.get("location")
        if isinstance(location, dict):
            for loc_field in LOCATION_FIELDS:
                full_field = f"location.{loc_field}"
                if location.get(loc_field) is not None and full_field not in supported:
                    span = _raw_value_span(location[loc_field])
                    if span is None:
                        location[loc_field] = None
                        changes.append(f"events[{index}].{full_field}:preuve_absente")
                    else:
                        verified_spans.append(span)

        # Récupération ciblée de la preuve event_type : uniquement si la citation rejetée était
        # (a) un code enum de taxonomie recopié tel quel avec une autre preuve vérifiée dans le texte, ou
        # (b) une légère variante partageant au moins un mot significatif (>= 5 car.) présent dans le texte.
        if not (supported & {"event_type", "event_subtype"}) and rejected_event_quotes:
            anchor_span: tuple[int, int] | None = None
            for bad_q in rejected_event_quotes:
                anchor_span = _find_shared_word_span(bad_q)
                if anchor_span is not None:
                    break
            if anchor_span is None and verified_spans and any(q.strip().upper() in taxonomy_codes for q in rejected_event_quotes):
                anchor_span = verified_spans[0]
            if anchor_span is not None:
                anchor_quote = _enclosing_line_quote(*anchor_span)
                event["evidence"].append({"field": "event_type", "quote": anchor_quote})
                supported.add("event_type")
                changes.append(f"events[{index}].evidence.event_type:ancre_depuis_preuve_verifiee")

        ev_type = event.get("event_type")
        ev_sub = event.get("event_subtype")
        if isinstance(ev_type, str) and ev_type in tax["event_types"] and isinstance(ev_sub, str):
            if ev_sub not in tax["event_types"][ev_type]:
                parents = subtype_parents.get(ev_sub, [])
                if len(parents) == 1 and not ev_sub.startswith("OTHER"):
                    event["event_type"] = parents[0]
                    changes.append(f"events[{index}].event_type:aligne_sur_{ev_sub}")
                else:
                    event["event_subtype"] = None
                    changes.append(f"events[{index}].event_subtype:incompatible_efface")
    return repaired, changes


def reconcile_chunk_candidates(chunk_candidates: list[list[dict]]) -> list[dict]:
    """Réconcilie localement les candidats extraits des chunks d’un même message long."""
    reconciled: list[dict] = []
    for candidates in chunk_candidates:
        for candidate in candidates:
            merged = False
            for index, existing in enumerate(reconciled):
                if _are_same_local_event(existing, candidate):
                    reconciled[index] = _merge_local_candidates(existing, candidate)
                    merged = True
                    break
            if not merged:
                reconciled.append(candidate)
    return reconciled


def _evidence_spans(candidate: dict) -> list[tuple[int, int]]:
    return [(int(e["start_offset"]), int(e["end_offset"])) for e in candidate["evidence"]]


def _spans_overlap(spans_a: list[tuple[int, int]], spans_b: list[tuple[int, int]]) -> bool:
    for start_a, end_a in spans_a:
        for start_b, end_b in spans_b:
            if max(start_a, start_b) < min(end_a, end_b):
                return True
    return False


def _are_same_local_event(left: dict, right: dict) -> bool:
    if left["event_type"] != right["event_type"]:
        return False
    if (
        left["event_subtype"] is not None
        and right["event_subtype"] is not None
        and left["event_subtype"] != right["event_subtype"]
    ):
        return False

    for scalar in ("event_date_raw", "event_time_raw"):
        if left[scalar] is not None and right[scalar] is not None and left[scalar].lower() != right[scalar].lower():
            return False

    for loc_key in ("city_raw", "district_raw", "neighborhood_raw", "locality_raw"):
        lv, rv = left["location"][loc_key], right["location"][loc_key]
        if lv is not None and rv is not None and lv.lower() != rv.lower():
            return False

    for imp_key in IMPACT_FIELDS:
        lv, rv = left["impact"][imp_key], right["impact"][imp_key]
        if lv is not None and rv is not None and lv != rv:
            return False

    if _spans_overlap(_evidence_spans(left), _evidence_spans(right)):
        return True

    shared_anchor = any(
        left["location"][k] is not None
        and right["location"][k] is not None
        and left["location"][k].lower() == right["location"][k].lower()
        for k in ("city_raw", "neighborhood_raw", "locality_raw")
    )
    return shared_anchor and left["event_subtype"] == right["event_subtype"]


def _merge_local_candidates(primary: dict, secondary: dict) -> dict:
    merged_location = {
        k: primary["location"][k] if primary["location"][k] is not None else secondary["location"][k]
        for k in LOCATION_FIELDS
    }
    merged_impact = {
        k: primary["impact"][k] if primary["impact"][k] is not None else secondary["impact"][k]
        for k in IMPACT_FIELDS
    }
    merged_tags = list(primary["context_tags"])
    for tag in secondary["context_tags"]:
        if tag not in merged_tags:
            merged_tags.append(tag)

    merged_evidence = list(primary["evidence"])
    seen = {(e["field"], e["start_offset"], e["end_offset"]) for e in merged_evidence}
    for proof in secondary["evidence"]:
        key = (proof["field"], proof["start_offset"], proof["end_offset"])
        if key not in seen:
            seen.add(key)
            merged_evidence.append(proof)

    return {
        "event_type": primary["event_type"],
        "event_subtype": primary["event_subtype"] or secondary["event_subtype"],
        "event_date_raw": primary["event_date_raw"] or secondary["event_date_raw"],
        "event_time_raw": primary["event_time_raw"] or secondary["event_time_raw"],
        "location": merged_location,
        "impact": merged_impact,
        "context_tags": merged_tags,
        "weapon_raw": primary["weapon_raw"] or secondary["weapon_raw"],
        "factual_summary": (
            primary["factual_summary"]
            if len(primary["factual_summary"]) >= len(secondary["factual_summary"])
            else secondary["factual_summary"]
        ),
        "evidence": merged_evidence,
    }


class OllamaExtractionProvider:
    """Client d’extraction structurée Ollama pour Qwen 2.5:7b (aucun appel sous transaction SQL)."""

    def __init__(
        self,
        settings: Settings,
        *,
        prompt_version: str = PROMPT_VERSION,
        schema_version: str = SCHEMA_VERSION,
        max_chunk_chars: int = 6000,
        overlap_chars: int = 300,
        timeout: float = 120.0,
    ):
        self.settings = settings
        self.prompt_version = prompt_version
        self.schema_version = schema_version
        self.max_chunk_chars = max_chunk_chars
        self.overlap_chars = overlap_chars
        self.timeout = timeout
        self.taxonomy = load_taxonomy()
        self.json_schema = build_extraction_json_schema(self.taxonomy)
        self.system_prompt = build_extraction_system_prompt(self.taxonomy)

    def extract_message(
        self,
        *,
        source_message_id: int,
        message_id: int | str,
        clean_text: str,
        message_type: str = "message",
        published_at: datetime | str | None = None,
        model_digest: str | None = None,
    ) -> ExtractionResult:
        msg_id_str = str(message_id)
        if message_type == "service" or not clean_text.strip():
            empty_output = {
                "message_id": msg_id_str,
                "is_relevant": False,
                "events": [],
                "skipped_llm_reason": "service_message" if message_type == "service" else "empty_text",
            }
            return ExtractionResult(
                message_id=msg_id_str,
                is_relevant=False,
                candidates=[],
                raw_output=empty_output,
                model_id=self.settings.extraction_model,
                model_digest=model_digest,
                prompt_version=self.prompt_version,
                schema_version=self.schema_version,
                chunk_count=0,
                latency_ms=0,
            )

        chunks = chunk_clean_text(
            clean_text,
            source_message_id=source_message_id,
            max_chunk_chars=self.max_chunk_chars,
            overlap_chars=self.overlap_chars,
        )
        start_timer = perf_counter()
        chunk_candidates: list[list[dict]] = []
        chunk_raw_outputs: list[dict] = []

        for chunk in chunks:
            user_prompt = build_extraction_user_prompt(
                msg_id_str,
                chunk.text,
                published_at=published_at,
                chunk_index=chunk.chunk_index,
                total_chunks=len(chunks),
            )
            raw_response = self._call_ollama_generate(user_prompt)
            parsed = self._parse_response_json(raw_response, msg_id_str)
            repair_actions: list[str] = []
            try:
                _, validated = validate_extraction_payload(
                    parsed, clean_text, expected_message_id=msg_id_str, taxonomy=self.taxonomy,
                    chunk_start=chunk.start_offset, chunk_end=chunk.end_offset,
                )
            except ExtractionError as error:
                if error.error_code not in {"FABRICATED_EVIDENCE_QUOTE", "UNSUPPORTED_CRITICAL_FIELDS", "INCOMPATIBLE_EVENT_SUBTYPE"}:
                    raise
                repaired, repair_actions = repair_unproven_model_fields(
                    parsed, clean_text, taxonomy=self.taxonomy, chunk_start=chunk.start_offset, chunk_end=chunk.end_offset,
                )
                if not repair_actions:
                    raise
                try:
                    _, validated = validate_extraction_payload(
                        repaired, clean_text, expected_message_id=msg_id_str, taxonomy=self.taxonomy,
                        chunk_start=chunk.start_offset, chunk_end=chunk.end_offset,
                    )
                except ExtractionError:
                    raise error from None
            chunk_candidates.append(validated)
            chunk_output = {
                "chunk_index": chunk.chunk_index,
                "start_offset": chunk.start_offset,
                "end_offset": chunk.end_offset,
                "chunk_hash": chunk.chunk_hash,
                "output": parsed,
            }
            if repair_actions:
                chunk_output["repair_actions"] = repair_actions
            chunk_raw_outputs.append(chunk_output)

        reconciled = reconcile_chunk_candidates(chunk_candidates)
        elapsed_ms = max(1, int(round((perf_counter() - start_timer) * 1000)))
        combined_output = {
            "message_id": msg_id_str,
            "is_relevant": bool(reconciled),
            "events": reconciled,
            "chunks": chunk_raw_outputs,
        }
        return ExtractionResult(
            message_id=msg_id_str,
            is_relevant=bool(reconciled),
            candidates=reconciled,
            raw_output=combined_output,
            model_id=self.settings.extraction_model,
            model_digest=model_digest,
            prompt_version=self.prompt_version,
            schema_version=self.schema_version,
            chunk_count=len(chunks),
            latency_ms=elapsed_ms,
        )

    def _call_ollama_generate(self, prompt: str) -> dict:
        payload = {
            "model": self.settings.extraction_model,
            "stream": False,
            "format": self.json_schema,
            "options": {
                "temperature": 0,
                "seed": 42,
                "repeat_penalty": 1.15,
                "num_ctx": 4096,
                "num_predict": 1024,
            },
            "system": self.system_prompt,
            "prompt": prompt,
        }
        if self.settings.extraction_model.lower().startswith("qwen3"):
            payload["think"] = False
        request = Request(
            self.settings.ollama_base_url + "/api/generate",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        try:
            with build_opener(ProxyHandler({})).open(request, timeout=self.timeout) as response:
                body = response.read(4_194_305)
            if len(body) > 4_194_304:
                raise ExtractionError("Réponse Ollama trop volumineuse.", error_code="OLLAMA_OVERSIZED_RESPONSE")
            result = json.loads(body.decode("utf-8"))
            if not isinstance(result, dict):
                raise ExtractionError("Objet JSON Ollama attendu.", error_code="OLLAMA_INVALID_ENVELOPE")
            return result
        except (OSError, URLError) as error:
            timed_out = isinstance(error, TimeoutError) or isinstance(getattr(error, "reason", None), TimeoutError)
            raise ExtractionError(
                "Appel Ollama /api/generate hors délai." if timed_out else "Appel Ollama /api/generate impossible.",
                error_code="OLLAMA_TIMEOUT" if timed_out else "OLLAMA_UNREACHABLE",
                retryable=True,
            ) from None
        except (ValueError, UnicodeError) as error:
            if isinstance(error, ExtractionError):
                raise
            raise ExtractionError(
                "Enveloppe JSON Ollama invalide.",
                error_code="OLLAMA_INVALID_JSON",
                retryable=True,
            ) from None

    def _parse_response_json(self, response: dict, expected_message_id: str) -> dict:
        if response.get("done") is not True or response.get("model") != self.settings.extraction_model:
            raise ExtractionError(
                "Génération Ollama incomplète ou modèle inattendu.",
                error_code="OLLAMA_INCOMPLETE_GENERATION",
                retryable=True,
            )
        raw_text = response.get("response")
        if not isinstance(raw_text, str) or not raw_text.strip():
            raise ExtractionError("Sortie JSON du modèle vide.", error_code="EMPTY_MODEL_OUTPUT", retryable=True)
        try:
            parsed = json.loads(raw_text)
        except ValueError:
            truncated = response.get("done_reason") == "length"
            raise ExtractionError(
                "Sortie du modèle tronquée et non décodable en JSON." if truncated else "Sortie du modèle non décodable en JSON.",
                error_code="INVALID_MODEL_JSON",
                retryable=not truncated,
            ) from None
        if isinstance(parsed, dict) and parsed.get("message_id") != expected_message_id:
            parsed = {**parsed, "message_id": expected_message_id}
        return parsed


def process_next_extract_job(
    settings: Settings,
    queue: JobQueue,
    run_spec: ProcessingRunSpec,
    provider: OllamaExtractionProvider,
    *,
    worker_id: str = "extract-worker-1",
    lease_seconds: float = 180.0,
    now: datetime | None = None,
) -> dict | None:
    """Réserve un job EXTRACT, exécute l’extraction hors transaction SQL, puis persiste le résultat ou l’erreur."""
    claimed = queue.claim_next_job(
        worker_id=worker_id,
        stages=("EXTRACT",),
        processing_run_id=str(run_spec.processing_run_id),
        lease_seconds=lease_seconds,
        now=now,
    )
    if claimed is None:
        return None

    import psycopg
    with psycopg.connect(settings.database_url, autocommit=True) as connection:
        row = connection.execute(
            "SELECT message_id, message_type, clean_text, published_at "
            "FROM raw.source_messages WHERE source_message_id = %s",
            (claimed.source_message_id,),
        ).fetchone()
    if row is None:
        return queue.fail_job(
            job_id=claimed.job_id,
            worker_id=worker_id,
            lease_token=claimed.lease_token,
            error_code="SOURCE_MESSAGE_NOT_FOUND",
            error_detail="Message source introuvable dans raw.source_messages.",
            retryable=False,
            now=now,
        )

    message_id, message_type, clean_text, published_at = row[0], row[1], row[2], row[3]
    try:
        result = provider.extract_message(
            source_message_id=claimed.source_message_id,
            message_id=message_id,
            clean_text=clean_text,
            message_type=message_type,
            published_at=published_at,
        )
    except ExtractionError as error:
        return queue.fail_job(
            job_id=claimed.job_id,
            worker_id=worker_id,
            lease_token=claimed.lease_token,
            error_code=error.error_code,
            error_detail=str(error),
            retryable=error.retryable,
            now=now,
        )

    return queue.complete_extract_job(
        job_id=claimed.job_id,
        worker_id=worker_id,
        lease_token=claimed.lease_token,
        run_spec=run_spec,
        candidates=result.candidates,
        raw_output=result.raw_output,
        model_digest=result.model_digest,
        latency_ms=result.latency_ms,
        now=now,
    )


def evaluate_extraction_predictions(
    *,
    sample_records: list[dict],
    annotation_dataset: dict,
    predictions_by_sample_id: dict[str, dict],
) -> dict:
    """Compare des prédictions d’extraction aux seules annotations VALIDATED (HUMAN_REVIEWED)."""
    sources = {item["sample_id"]: item for item in sample_records}
    records = annotation_dataset.get("records", [])

    evaluated = 0
    skipped_draft = 0
    schema_valid_count = 0
    total_evidence_quotes = 0
    valid_evidence_quotes = 0
    gold_null_impacts = 0
    preserved_null_impacts = 0
    exact_impact_matches = 0
    total_impact_comparisons = 0
    event_count_exact_matches = 0

    tp = fp = tn = fn = 0
    type_matches = 0
    subtype_matches = 0
    paired_event_count = 0
    per_type_counts: dict[str, Counter] = {}
    latencies: list[int] = []
    taxonomy = load_taxonomy()

    for record in records:
        sample_id = record["sample_id"]
        annotation = record["annotation"]
        if annotation.get("status") != "VALIDATED" or annotation.get("annotation_method") != "HUMAN_REVIEWED":
            skipped_draft += 1
            continue
        if sample_id not in predictions_by_sample_id:
            continue

        evaluated += 1
        source_text = normalize_text(sources[sample_id].get("raw_text") or "")
        gold_relevant = bool(annotation["is_relevant"])
        gold_events = annotation.get("events") or []

        pred_entry = predictions_by_sample_id[sample_id]
        if isinstance(pred_entry.get("latency_ms"), int):
            latencies.append(int(pred_entry["latency_ms"]))

        pred_payload = pred_entry.get("payload", pred_entry)
        try:
            pred_relevant, pred_events = validate_extraction_payload(
                pred_payload, source_text, taxonomy=taxonomy
            )
            schema_valid_count += 1
        except ExtractionError:
            pred_relevant = False
            pred_events = []

        for ev in pred_payload.get("events") or [] if isinstance(pred_payload, dict) else []:
            if isinstance(ev, dict) and isinstance(ev.get("evidence"), list):
                for proof in ev["evidence"]:
                    total_evidence_quotes += 1
                    if isinstance(proof, dict) and isinstance(proof.get("quote"), str):
                        try:
                            locate_quote_offsets(source_text, proof["quote"])
                            valid_evidence_quotes += 1
                        except ExtractionError:
                            pass

        if gold_relevant and pred_relevant:
            tp += 1
        elif not gold_relevant and pred_relevant:
            fp += 1
        elif not gold_relevant and not pred_relevant:
            tn += 1
        else:
            fn += 1

        if len(gold_events) == len(pred_events):
            event_count_exact_matches += 1

        paired = _pair_gold_and_predicted_events(gold_events, pred_events)
        for gold_ev, pred_ev in paired:
            g_type = gold_ev["event_type"]
            per_type_counts.setdefault(g_type, Counter())
            if pred_ev is None:
                per_type_counts[g_type]["fn"] += 1
                continue
            paired_event_count += 1
            p_type = pred_ev["event_type"]
            per_type_counts.setdefault(p_type, Counter())
            if g_type == p_type:
                type_matches += 1
                per_type_counts[g_type]["tp"] += 1
            else:
                per_type_counts[g_type]["fn"] += 1
                per_type_counts[p_type]["fp"] += 1

            if gold_ev.get("event_subtype") == pred_ev.get("event_subtype"):
                subtype_matches += 1

            for imp_key in IMPACT_FIELDS:
                g_val = gold_ev["impact"].get(imp_key)
                p_val = pred_ev["impact"].get(imp_key)
                total_impact_comparisons += 1
                if g_val == p_val:
                    exact_impact_matches += 1
                if g_val is None:
                    gold_null_impacts += 1
                    if p_val is None:
                        preserved_null_impacts += 1

    precision = tp / (tp + fp) if (tp + fp) > 0 else 1.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 1.0
    rel_f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0

    type_f1_scores = []
    for counts in per_type_counts.values():
        c_tp, c_fp, c_fn = counts["tp"], counts["fp"], counts["fn"]
        if (c_tp + c_fp + c_fn) > 0:
            denom = 2 * c_tp + c_fp + c_fn
            type_f1_scores.append((2 * c_tp / denom) if denom > 0 else 0.0)
    macro_type_f1 = sum(type_f1_scores) / len(type_f1_scores) if type_f1_scores else 1.0

    schema_rate = schema_valid_count / evaluated if evaluated > 0 else 1.0
    quote_rate = valid_evidence_quotes / total_evidence_quotes if total_evidence_quotes > 0 else 1.0
    null_pres_rate = preserved_null_impacts / gold_null_impacts if gold_null_impacts > 0 else 1.0
    type_acc = type_matches / paired_event_count if paired_event_count > 0 else 1.0
    subtype_acc = subtype_matches / paired_event_count if paired_event_count > 0 else 1.0
    impact_acc = exact_impact_matches / total_impact_comparisons if total_impact_comparisons > 0 else 1.0

    sorted_lat = sorted(latencies)
    p50_ms = sorted_lat[len(sorted_lat) // 2] if sorted_lat else 0
    p95_ms = sorted_lat[min(len(sorted_lat) - 1, math.floor(len(sorted_lat) * 0.95))] if sorted_lat else 0

    return {
        "evaluated_messages": evaluated,
        "skipped_draft_messages": skipped_draft,
        "schema_compliance_rate": round(schema_rate, 4),
        "evidence_exact_quote_rate": round(quote_rate, 4),
        "null_impact_preservation_rate": round(null_pres_rate, 4),
        "event_count_exact_match_rate": round(event_count_exact_matches / evaluated, 4) if evaluated > 0 else 1.0,
        "relevance": {
            "tp": tp,
            "fp": fp,
            "tn": tn,
            "fn": fn,
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(rel_f1, 4),
        },
        "event_type": {
            "paired_events": paired_event_count,
            "accuracy": round(type_acc, 4),
            "macro_f1": round(macro_type_f1, 4),
        },
        "event_subtype": {
            "paired_events": paired_event_count,
            "accuracy": round(subtype_acc, 4),
        },
        "impact_exact_match_rate": round(impact_acc, 4),
        "latency_ms": {
            "count": len(sorted_lat),
            "p50": p50_ms,
            "p95": p95_ms,
            "max": max(sorted_lat) if sorted_lat else 0,
        },
        "proposed_targets_check": {
            "schema_100pct": schema_rate == 1.0,
            "evidence_exact_100pct": quote_rate == 1.0,
            "relevance_precision_ge_90pct": precision >= 0.90,
            "event_type_macro_f1_ge_85pct": macro_type_f1 >= 0.85,
            "event_subtype_acc_ge_75pct": subtype_acc >= 0.75,
            "null_preservation_ge_98pct": null_pres_rate >= 0.98,
            "latency_p50_lt_5000ms": p50_ms < 5000,
        },
    }


def _pair_gold_and_predicted_events(gold_events: list[dict], pred_events: list[dict]) -> list[tuple[dict, dict | None]]:
    remaining = list(pred_events)
    pairs: list[tuple[dict, dict | None]] = []
    for gold in gold_events:
        best_idx = None
        best_score = -1
        for idx, cand in enumerate(remaining):
            score = 0
            if cand.get("event_type") == gold.get("event_type"):
                score += 4
            if cand.get("event_subtype") == gold.get("event_subtype"):
                score += 2
            if cand.get("location", {}).get("city_raw") == gold.get("location", {}).get("city_raw"):
                score += 1
            if score > best_score:
                best_score = score
                best_idx = idx
        if best_idx is not None:
            pairs.append((gold, remaining.pop(best_idx)))
        else:
            pairs.append((gold, None))
    return pairs


SYNTHETIC_CONTRACT_CASES = (
    (
        "zero_event",
        "Bonjour à tous, nous vous souhaitons une excellente journée.",
        0,
    ),
    (
        "single_event",
        "Un grave accident de la route à Yaoundé ce matin a fait 2 morts et 3 blessés.",
        1,
    ),
    (
        "two_events",
        "Un incendie a ravagé un entrepôt à Douala hier soir, faisant 1 blessé. "
        "Dans un autre fait distinct à Bafoussam, la gendarmerie a arrêté 4 braqueurs lors d'un raid.",
        2,
    ),
)


def run_extraction_contract_smoke(settings: Settings, timeout: float = 180.0) -> dict:
    """Vérifie en conditions réelles le contrat JSON complet V4.4 §7 avec Ollama sur cas synthétiques."""
    provider = OllamaExtractionProvider(settings, timeout=timeout)
    case_reports = []
    for case_name, text, expected_count in SYNTHETIC_CONTRACT_CASES:
        res = provider.extract_message(
            source_message_id=1,
            message_id=case_name,
            clean_text=text,
            message_type="message",
        )
        if len(res.candidates) != expected_count:
            raise ExtractionError(
                f"Cas synthétique {case_name} : {len(res.candidates)} candidat(s) extrait(s), {expected_count} attendu(s).",
                error_code="SMOKE_COUNT_MISMATCH",
            )
        case_reports.append({
            "case": case_name,
            "expected_candidates": expected_count,
            "extracted_candidates": len(res.candidates),
            "event_types": [c["event_type"] for c in res.candidates],
            "latency_ms": res.latency_ms,
        })
    return {
        "status": "OK",
        "model": settings.extraction_model,
        "prompt_version": provider.prompt_version,
        "schema_version": provider.schema_version,
        "cases": case_reports,
        "holdout_evaluated": False,
    }

