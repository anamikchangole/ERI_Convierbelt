import json
from datetime import datetime, timezone
from typing import Any, Dict

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest, RandomForestClassifier
from sklearn.metrics import (
    accuracy_score,
    classification_report,
    confusion_matrix,
    precision_recall_fscore_support,
)
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.preprocessing import StandardScaler

from backend.config import settings
from backend.ml.dataset_generator import generate_synthetic_dataset
from backend.ml.features import FEATURE_NAMES


DATASET_VERSION = "2026-12-06-imu-orient-v2"


def train_models(force_regenerate: bool = False) -> Dict[str, Any]:
    """Train Random Forest Classifier (supervised) and Isolation Forest (unknown anomaly detector)
    using GroupShuffleSplit by run_id so zero run leakage occurs between train and test.
    Clearly tracks synthetic evaluation separately from real hardware validation.
    """
    dataset_path = settings.datasets_dir / "synthetic_conveyor_dataset.csv"
    if force_regenerate or not dataset_path.exists():
        df = generate_synthetic_dataset(output_path=dataset_path)
    else:
        df = pd.read_csv(dataset_path)

    X = df[FEATURE_NAMES].values
    y = df["label"].values
    groups = df["run_id"].values

    splitter = StratifiedGroupKFold(n_splits=4, shuffle=True, random_state=42)
    cv_accs = []
    fold_splits = list(splitter.split(X, y, groups=groups))
    for tr_i, te_i in fold_splits:
        sc = StandardScaler()
        X_tr_cv = sc.fit_transform(X[tr_i])
        X_te_cv = sc.transform(X[te_i])
        rf_cv = RandomForestClassifier(
            n_estimators=250,
            max_depth=None,
            min_samples_leaf=1,
            max_features="sqrt",
            class_weight="balanced_subsample",
            random_state=42,
            n_jobs=-1,
        )
        rf_cv.fit(X_tr_cv, y[tr_i])
        cv_accs.append(float(accuracy_score(y[te_i], rf_cv.predict(X_te_cv))))

    train_idx, test_idx = fold_splits[0]

    X_train, X_test = X[train_idx], X[test_idx]
    y_train, y_test = y[train_idx], y[test_idx]

    scaler = StandardScaler()
    X_train_scaled = scaler.fit_transform(X_train)
    X_test_scaled = scaler.transform(X_test)

    rf_model = RandomForestClassifier(
        n_estimators=300,
        max_depth=None,
        min_samples_leaf=1,
        max_features="sqrt",
        class_weight="balanced_subsample",
        random_state=42,
        n_jobs=-1,
    )
    rf_model.fit(X_train_scaled, y_train)

    y_pred = rf_model.predict(X_test_scaled)
    classes = list(rf_model.classes_)
    acc = float(accuracy_score(y_test, y_pred))
    prec, rec, f1, _ = precision_recall_fscore_support(y_test, y_pred, average="weighted", zero_division=0)
    cm = confusion_matrix(y_test, y_pred, labels=classes).tolist()
    per_class = classification_report(y_test, y_pred, labels=classes, output_dict=True, zero_division=0)

    # Train Isolation Forest strictly on Normal training runs for unknown anomaly detection
    normal_mask = y_train == "Normal"
    X_normal_train = X_train_scaled[normal_mask]
    iso_model = IsolationForest(
        n_estimators=200,
        contamination=0.015,
        random_state=42,
        n_jobs=-1,
    )
    iso_model.fit(X_normal_train)

    # Check hardware validation if real hardware labelled observations exist
    hw_path = settings.datasets_dir / "hardware_observations.csv"
    hw_validation: Dict[str, Any] = {
        "available": False,
        "sample_count": 0,
        "accuracy": None,
        "note": "No labelled physical ESP32 hardware observations recorded yet.",
    }
    if hw_path.exists():
        hw_df = pd.read_csv(hw_path)
        if len(hw_df) >= 5:
            X_hw = scaler.transform(hw_df[FEATURE_NAMES].values)
            y_hw = hw_df["label"].values
            y_hw_pred = rf_model.predict(X_hw)
            hw_validation = {
                "available": True,
                "sample_count": int(len(hw_df)),
                "accuracy": round(float(accuracy_score(y_hw, y_hw_pred)), 4),
                "note": "Evaluated on labelled physical ESP32 observations.",
            }

    model_version = f"rf-iso-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}"
    joblib.dump(rf_model, settings.trained_models_dir / "rf_model.joblib")
    joblib.dump(iso_model, settings.trained_models_dir / "iso_model.joblib")
    joblib.dump(scaler, settings.trained_models_dir / "scaler.joblib")

    importances = {
        FEATURE_NAMES[i]: round(float(imp), 4)
        for i, imp in enumerate(rf_model.feature_importances_)
    }

    metadata = {
        "model_version": model_version,
        "dataset_version": DATASET_VERSION,
        "trained_at": datetime.now(timezone.utc).isoformat(),
        "feature_names": FEATURE_NAMES,
        "classes": classes,
        "split_method": "StratifiedGroupKFold (4-fold by run_id, zero run leakage)",
        "synthetic_validation": {
            "train_samples": int(len(X_train)),
            "test_samples": int(len(X_test)),
            "accuracy": round(acc, 4),
            "cv_mean_accuracy": round(float(np.mean(cv_accs)), 4),
            "precision_weighted": round(float(prec), 4),
            "recall_weighted": round(float(rec), 4),
            "f1_weighted": round(float(f1), 4),
            "confusion_matrix": cm,
            "per_class": per_class,
        },
        "hardware_validation": hw_validation,
        "feature_importances": importances,
    }

    with open(settings.trained_models_dir / "model_metadata.json", "w", encoding="utf-8") as f:
        json.dump(metadata, f, indent=2)

    return metadata
