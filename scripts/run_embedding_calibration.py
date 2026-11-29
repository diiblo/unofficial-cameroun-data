#!/usr/bin/env python3
"""Exécuter le diagnostic de rappel multi-voisins et d’isolation de recette (Gate 7) ; sorties privées."""

import argparse
from hashlib import sha256
import math
from pathlib import Path

from annotation_review import require
from prepare_matching_review import encoded, write_outputs
from telegram_data.matching_evaluation import MatchingEvaluationError, read_json
from telegram_data.matching_probe import run_neighbor_recall_calibration
from telegram_data.settings import Settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("benchmark", "matching", "sources", "coverage-review", "coverage-sample", "extraction-cache", "output-dir"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--timeout", type=float, default=180)
    args = parser.parse_args()
    try:
        require(math.isfinite(args.timeout) and 0 < args.timeout <= 300, "Délai invalide.")
        private = Path(__file__).resolve().parents[1] / "data/private"
        require(args.output_dir.resolve().is_relative_to(private.resolve()), "Sortie privée obligatoire.")
        require(not (args.output_dir / "recall_metrics.json").exists(), "Utiliser une nouvelle sortie.")
        benchmark = read_json(args.benchmark)
        for name in ("matching", "sources"):
            require(
                sha256(getattr(args, name).read_bytes()).hexdigest() == benchmark["provenance"][name + "_sha256"],
                "Entrée différente du benchmark.",
            )
        report = run_neighbor_recall_calibration(
            benchmark,
            read_json(args.matching),
            read_json(args.sources),
            read_json(args.coverage_review),
            read_json(args.coverage_sample),
            Settings.from_env(),
            cache_path=args.extraction_cache,
            timeout=args.timeout,
        )
        write_outputs(args.output_dir, {"recall_metrics.json": encoded(report)})
        print(encoded(report), end="")
    except MatchingEvaluationError as error:
        if str(error) in {"EXTRACTION_CACHE_MISSING", "EXTRACTION_CACHE_INVALID", "EXTRACTION_CACHE_INCOMPATIBLE"}:
            parser.error("Cache d’extraction absent, invalide ou incompatible.")
        parser.error("Diagnostic Gate 7 impossible : vérifier le benchmark et les sources.")
    except (ValueError, KeyError, TypeError, OSError):
        parser.error("Diagnostic Gate 7 impossible : vérifier les entrées, le modèle et la destination privée.")


if __name__ == "__main__":
    main()
