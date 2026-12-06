import json
from typing import Any, Dict, Optional

import joblib
import numpy as np

from backend.config import settings
from backend.ml.features import CLASS_TO_CATEGORY, FEATURE_NAMES, vector_to_list
from backend.ml.trainer import DATASET_VERSION, train_models


class MLPredictor:
    """Real-time Random Forest + Isolation Forest inference engine."""

    def __init__(self):
        self.rf_model = None
        self.iso_model = None
        self.scaler = None
        self.metadata: Dict[str, Any] = {}
        self.loaded: bool = False
        self.ensure_loaded()

    def ensure_loaded(self) -> None:
        rf_path = settings.trained_models_dir / "rf_model.joblib"
        iso_path = settings.trained_models_dir / "iso_model.joblib"
        scaler_path = settings.trained_models_dir / "scaler.joblib"
        meta_path = settings.trained_models_dir / "model_metadata.json"

        needs_retrain = not (rf_path.exists() and iso_path.exists() and scaler_path.exists())
        if not needs_retrain and meta_path.exists():
            try:
                with open(meta_path, "r", encoding="utf-8") as f:
                    meta = json.load(f)
                if meta.get("dataset_version") != DATASET_VERSION:
                    needs_retrain = True
            except Exception:
                needs_retrain = True
        elif not meta_path.exists():
            needs_retrain = True

        if needs_retrain:
            train_models(force_regenerate=True)

        self.rf_model = joblib.load(rf_path)
        self.iso_model = joblib.load(iso_path)
        self.scaler = joblib.load(scaler_path)
        if meta_path.exists():
            with open(meta_path, "r", encoding="utf-8") as f:
                self.metadata = json.load(f)
        self.loaded = True

    def reload(self) -> None:
        self.loaded = False
        self.ensure_loaded()

    def predict(self, feature_dict: Dict[str, float]) -> Dict[str, Any]:
        if not self.loaded:
            self.ensure_loaded()

        raw_vec = np.array([vector_to_list(feature_dict)], dtype=float)
        scaled_vec = self.scaler.transform(raw_vec)

        probs = self.rf_model.predict_proba(scaled_vec)[0]
        classes = list(self.rf_model.classes_)
        best_idx = int(np.argmax(probs))
        predicted_label = str(classes[best_idx])
        confidence = float(probs[best_idx])

        prob_map = {str(cls): round(float(p), 4) for cls, p in zip(classes, probs)}

        iso_pred = int(self.iso_model.predict(scaled_vec)[0])  # -1 = outlier, 1 = normal
        iso_score = float(self.iso_model.decision_function(scaled_vec)[0])
        is_unknown_anomaly = bool(iso_pred == -1 and (predicted_label == "Normal" or confidence < 0.55))

        return {
            "predicted_label": predicted_label,
            "predicted_category": CLASS_TO_CATEGORY.get(predicted_label, "Unknown Anomaly"),
            "confidence": round(confidence, 4),
            "probabilities": prob_map,
            "anomaly_score": round(iso_score, 4),
            "is_unknown_anomaly": is_unknown_anomaly,
            "iso_outlier_flag": bool(iso_pred == -1),
            "model_version": self.metadata.get("model_version", "rf-iso-v1"),
            "scaled_vector": scaled_vec,
            "predicted_class_index": best_idx,
        }
