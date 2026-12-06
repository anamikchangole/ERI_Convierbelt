#!/usr/bin/env python3
"""Train Random Forest & Isolation Forest models and print evaluation metrics."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.ml.trainer import train_models  # noqa: E402

if __name__ == "__main__":
    force = "--regenerate" in sys.argv
    meta = train_models(force_regenerate=force)
    print(json.dumps({
        "model_version": meta["model_version"],
        "split_method": meta["split_method"],
        "synthetic_accuracy": meta["synthetic_validation"]["accuracy"],
        "f1_weighted": meta["synthetic_validation"]["f1_weighted"],
        "hardware_validation": meta["hardware_validation"],
    }, indent=2))
