#!/usr/bin/env python3
"""Exécuter le diagnostic des seules paires validées ; sorties privées, hors base métier."""

import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
import sys

from annotation_review import require
from prepare_matching_review import encoded, write_outputs
from telegram_data.matching_evaluation import MatchingEvaluationError, evaluate_matching_predictions, read_json
from telegram_data.matching_probe import run_pairwise_calibration
from telegram_data.settings import Settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("benchmark","matching","sources","output-dir"):
        parser.add_argument("--"+name,type=Path,required=True)
    parser.add_argument("--timeout",type=float,default=180)
    parser.add_argument("--max-new-extractions",type=int,default=1)
    args = parser.parse_args()
    try:
        require(math.isfinite(args.timeout) and 0 < args.timeout <= 300, "Délai invalide.")
        private = Path(__file__).resolve().parents[1]/"data/private"
        require(args.output_dir.resolve().is_relative_to(private.resolve()), "Sortie privée obligatoire.")
        require(not any((args.output_dir/name).exists() for name in ("predictions.json","metrics.json")), "Utiliser une nouvelle sortie.")
        benchmark = read_json(args.benchmark)
        for name in ("matching","sources"):
            require(sha256(getattr(args,name).read_bytes()).hexdigest() == benchmark["provenance"][name+"_sha256"], "Entrée différente du benchmark.")
        predictions = run_pairwise_calibration(benchmark,read_json(args.matching),read_json(args.sources),Settings.from_env(),
            timeout=args.timeout,cache_path=args.output_dir/"extraction_cache.json",
            max_new_extractions=args.max_new_extractions,
            progress=lambda count:print(f"Extraction de calibration : {count} publication(s) traitée(s).",file=sys.stderr,flush=True))
        if predictions.get("status") == "PARTIAL_EXTRACTIONS":
            print(encoded(predictions),end="")
            return
        metrics = evaluate_matching_predictions(benchmark,predictions)
        write_outputs(args.output_dir,{"predictions.json":encoded(predictions),"metrics.json":encoded(metrics)})
        print(encoded(metrics),end="")
    except MatchingEvaluationError as error:
        if str(error) in {"EXTRACTION_CACHE_INVALID", "EXTRACTION_CACHE_INCOMPATIBLE"}:
            parser.error("Cache d’extraction invalide ou incompatible : choisir un nouveau dossier privé.")
        parser.error("Diagnostic impossible : vérifier le benchmark et les sources.")
    except (ValueError,KeyError,TypeError,OSError):
        parser.error("Diagnostic impossible : vérifier les entrées, les modèles et la destination privée.")


if __name__ == "__main__":
    main()
