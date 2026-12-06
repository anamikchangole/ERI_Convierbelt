from typing import Any, Dict, List
import numpy as np
import shap

from backend.ml.features import (
    EXPECTED_RANGES,
    FEATURE_DISPLAY_NAMES,
    FEATURE_NAMES,
)


RECOMMENDED_ACTIONS: Dict[str, str] = {
    "Normal": "Continue normal monitoring. No corrective action required.",
    "Mechanical Overload": "Reduce conveyor payload, inspect drive roller tension, and check for partial belt obstruction.",
    "Motor Stall": "Keep motor locked out, clear physical jam in gearbox/rollers, and inspect BTS7960/motor winding.",
    "Bearing / Imbalance Vibration": "Inspect drive/idle roller bearings for wear, lubricate pivots, and tighten shaft coupler.",
    "Motor Overheating": "Allow motor to cool below 45°C, verify DS18B20 mounting, and reduce sustained mechanical load.",
    "Mechanical Friction": "Check belt alignment against guide rails, clean belt underside, and lubricate roller bearings.",
    "Sensor Fault": "Inspect sensor wiring (I2C GPIO21/22, DS18B20 GPIO4, A3144 GPIO32) and verify power rails.",
    "Cyberattack": "Audit session authentication logs, verify operator token/HMAC integrity, and inspect serial/network bridge.",
}

AFFECTED_COMPONENTS: Dict[str, str] = {
    "Normal": "None",
    "Mechanical Overload": "12V DC Geared Motor & Drive Roller",
    "Motor Stall": "12V DC Geared Motor / Gearbox",
    "Bearing / Imbalance Vibration": "Roller Bearings / Shaft Coupler",
    "Motor Overheating": "12V DC Motor Winding",
    "Mechanical Friction": "Conveyor Belt / Guide Rails / Idle Roller",
    "Sensor Fault": "Affected Telemetry Sensor Module",
    "Cyberattack": "Control & Telemetry Communication Channel",
}


class ShapExplainerService:
    """Computes genuine local SHAP feature attributions using shap.TreeExplainer
    on the trained RandomForestClassifier. Deterministic safety rules are kept
    strictly separate from SHAP model attributions.
    """

    def __init__(self, rf_model: Any):
        self._rf_model = rf_model
        self._explainer = shap.TreeExplainer(rf_model)

    def refresh_model(self, rf_model: Any) -> None:
        self._rf_model = rf_model
        self._explainer = shap.TreeExplainer(rf_model)

    def explain(
        self,
        feature_dict: Dict[str, float],
        scaled_vector: np.ndarray,
        predicted_label: str,
        class_index: int,
        confidence: float,
    ) -> Dict[str, Any]:
        shap_vals = self._explainer.shap_values(scaled_vector)

        # Handle SHAP output shapes across shap versions:
        # Either list of (1, n_features) arrays OR ndarray (1, n_features, n_classes)
        if isinstance(shap_vals, list):
            class_shap = np.asarray(shap_vals[class_index])[0]
            expected_val = self._explainer.expected_value
            base_val = float(expected_val[class_index]) if isinstance(expected_val, (list, np.ndarray)) else float(expected_val)
        else:
            arr = np.asarray(shap_vals)
            if arr.ndim == 3:
                class_shap = arr[0, :, class_index]
                ev = self._explainer.expected_value
                base_val = float(ev[class_index]) if isinstance(ev, (list, np.ndarray)) else float(ev)
            else:
                class_shap = arr[0]
                base_val = float(np.asarray(self._explainer.expected_value).ravel()[0])

        contributions: List[Dict[str, Any]] = []
        for idx, fname in enumerate(FEATURE_NAMES):
            s_val = float(class_shap[idx])
            raw_val = float(feature_dict[fname])
            exp_low, exp_high = EXPECTED_RANGES[fname]
            within_range = exp_low <= raw_val <= exp_high
            contributions.append({
                "feature": fname,
                "display_name": FEATURE_DISPLAY_NAMES[fname],
                "shap_value": round(s_val, 5),
                "abs_shap": round(abs(s_val), 5),
                "direction": "POSITIVE" if s_val >= 0 else "NEGATIVE",
                "actual_value": round(raw_val, 3),
                "expected_min": exp_low,
                "expected_max": exp_high,
                "within_expected_range": within_range,
            })

        contributions.sort(key=lambda item: item["abs_shap"], reverse=True)
        top_features = contributions[:8]

        # Build genuine human-readable explanation from top positive SHAP drivers
        pos_drivers = [c for c in top_features if c["shap_value"] > 0][:3]
        if pos_drivers:
            parts = []
            for d in pos_drivers:
                status_word = "elevated" if d["actual_value"] > d["expected_max"] else (
                    "reduced" if d["actual_value"] < d["expected_min"] else "observed"
                )
                parts.append(f"{status_word} {d['display_name']} ({d['actual_value']})")
            driver_text = ", ".join(parts)
            human_explanation = (
                f"{driver_text} contributed most strongly (SHAP={sum(d['shap_value'] for d in pos_drivers):+.3f}) "
                f"to the Random Forest '{predicted_label}' prediction ({confidence * 100:.1f}% probability)."
            )
        else:
            human_explanation = (
                f"Combined feature baseline aligned with '{predicted_label}' "
                f"({confidence * 100:.1f}% probability)."
            )

        return {
            "predicted_label": predicted_label,
            "affected_component": AFFECTED_COMPONENTS.get(predicted_label, "Conveyor Subsystem"),
            "confidence": round(confidence, 4),
            "base_value": round(base_val, 4),
            "top_features": top_features,
            "all_features": contributions,
            "human_explanation": human_explanation,
            "recommended_action": RECOMMENDED_ACTIONS.get(
                predicted_label, "Inspect conveyor assembly and verify sensor telemetry."
            ),
        }
