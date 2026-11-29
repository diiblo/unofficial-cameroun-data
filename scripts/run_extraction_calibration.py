#!/usr/bin/env python3
"""Exécuter le diagnostic d’extraction IA (Gate 5) par tranche sur les seules annotations validées ; sorties privées."""

import argparse
from hashlib import sha256
import math
from pathlib import Path
import sys

from annotation_review import require
from prepare_matching_review import encoded, write_outputs
from telegram_data.matching_evaluation import MatchingEvaluationError, read_json
from telegram_data.matching_probe import run_extraction_calibration
from telegram_data.settings import Settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("sample", "review", "output-dir"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--seed-cache", type=Path, default=None)
    parser.add_argument("--timeout", type=float, default=180)
    parser.add_argument("--max-new-extractions", type=int, default=1)
    args = parser.parse_args()
    try:
        require(math.isfinite(args.timeout) and 0 < args.timeout <= 300, "Délai invalide.")
        private = Path(__file__).resolve().parents[1] / "data/private"
        require(args.output_dir.resolve().is_relative_to(private.resolve()), "Sortie privée obligatoire.")
        require(
            not any((args.output_dir / name).exists() for name in ("predictions.json", "metrics.json")),
            "Utiliser une nouvelle sortie.",
        )
        sample_sha256 = sha256(args.sample.read_bytes()).hexdigest()
        result = run_extraction_calibration(
            read_json(args.sample),
            read_json(args.review),
            Settings.from_env(),
            sample_sha256=sample_sha256,
            timeout=args.timeout,
            cache_path=args.output_dir / "extraction_cache.json",
            seed_cache_path=args.seed_cache,
            max_new_extractions=args.max_new_extractions,
            progress=lambda count: print(
                f"Extraction de calibration Gate 5 : {count} publication(s) en cache.", file=sys.stderr, flush=True
            ),
        )
        if result.get("status") == "PARTIAL_EXTRACTIONS":
            print(encoded(result), end="")
            return
        write_outputs(
            args.output_dir,
            {
                "predictions.json": encoded(result["predictions"]),
                "metrics.json": encoded(result["metrics"]),
            },
        )
        print(encoded(result["metrics"]), end="")
    except MatchingEvaluationError as error:
        if str(error) in {"EXTRACTION_CACHE_INVALID", "EXTRACTION_CACHE_INCOMPATIBLE"}:
            parser.error("Cache d’extraction invalide ou incompatible : choisir un nouveau dossier privé.")
        parser.error("Diagnostic Gate 5 impossible : vérifier l’échantillon et les annotations.")
    except (ValueError, KeyError, TypeError, OSError):
        parser.error("Diagnostic Gate 5 impossible : vérifier les entrées, le modèle et la destination privée.")


if __name__ == "__main__":
    main()
