"""Cached, validated access to the trained CareGrid ICU prototype model."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd

MODELS_DIR = Path(__file__).resolve().parents[1] / "models"
MODEL_PATH = MODELS_DIR / "caregrid_icu_model.joblib"
METADATA_PATH = MODELS_DIR / "model_metadata.json"


class FeatureValidationError(ValueError):
    """A client supplied incomplete, prohibited, or unsuitable feature data."""


@lru_cache(maxsize=1)
def load_metadata() -> dict | None:
    if not METADATA_PATH.is_file():
        return None
    return json.loads(METADATA_PATH.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_model():
    """Load once per process; return None when no trained artifact exists."""
    return joblib.load(MODEL_PATH) if MODEL_PATH.is_file() else None


def _required_features() -> list[str]:
    metadata = load_metadata()
    if metadata is None:
        raise RuntimeError("Model metadata is unavailable.")
    return metadata["feature_names"]


def _validate_record(features: dict[str, Any]) -> dict[str, Any]:
    prohibited = sorted({"recordid", "In-hospital_death"}.intersection(features))
    if prohibited:
        raise FeatureValidationError(f"Prohibited model input field(s): {', '.join(prohibited)}.")
    if not isinstance(features, dict):
        raise FeatureValidationError("ICU features must be an object.")
    # Reindexing creates NaN for optional absent fields. The fitted training pipeline
    # then applies its own median/mode imputers, rather than inventing measurements.
    return {field: features.get(field, np.nan) for field in _required_features()}


def _frame(records: list[dict[str, Any]]) -> pd.DataFrame:
    cleaned = [_validate_record(record) for record in records]
    frame = pd.DataFrame(cleaned, columns=_required_features())
    frame = frame.where(frame.ne(""), np.nan)
    preprocessor = load_model().named_steps["preprocessor"]
    numeric_columns = next((columns for name, _, columns in preprocessor.transformers_
                            if name == "numeric"), [])
    for column in numeric_columns:
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    return frame


def predict(features: dict[str, Any]) -> float:
    """Return a model-estimated probability of the observed ICU outcome."""
    model = load_model()
    if model is None:
        raise RuntimeError("No trained ICU model is available.")
    probability = float(model.predict_proba(_frame([features]))[0, 1])
    if not np.isfinite(probability):
        raise RuntimeError("The trained model returned an invalid probability.")
    return min(max(probability, 0.0), 1.0)


def predict_outcome_risk(patient_features: dict[str, Any]) -> dict[str, Any]:
    """Return a safe, model-derived outcome-risk signal for arbitration."""
    probability = predict(patient_features)
    metadata = load_metadata()
    return {"model_type": metadata["model_type"], "target": metadata["target_column"],
            "probability": probability, "risk_score": round(probability * 100, 2),
            "feature_count": metadata["feature_count"],
            "preprocessing": "Absent optional features are passed to the fitted training imputer."}


def predict_batch(records: list[dict[str, Any]]) -> list[float]:
    """Predict validated records; callers can validate records individually for partial success."""
    model = load_model()
    if model is None:
        raise RuntimeError("No trained ICU model is available.")
    probabilities = model.predict_proba(_frame(records))[:, 1]
    return [min(max(float(probability), 0.0), 1.0) for probability in probabilities]


def status() -> dict:
    metadata = load_metadata()
    if load_model() is None or metadata is None:
        return {"model_available": False, "message": "No trained model artifact is available."}
    return {"model_available": True, "model_type": metadata["model_type"],
            "target": metadata["target_column"], "feature_count": metadata["feature_count"],
            "trained_at": metadata["training_timestamp"], "metrics": metadata["metrics"],
            "train_record_count": metadata["train_record_count"], "test_record_count": metadata["test_record_count"],
            "class_distribution": metadata["class_distribution"],
            "positive_class_prevalence": metadata["positive_class_prevalence"],
            "predicted_probability_distribution": metadata.get("predicted_probability_distribution")}


def feature_importance() -> dict:
    model, metadata = load_model(), load_metadata()
    if model is None or metadata is None:
        raise RuntimeError("No trained ICU model is available.")
    names = model.named_steps["preprocessor"].get_feature_names_out().tolist()
    coefficients = model.named_steps["model"].coef_[0]
    values = [{"feature": feature, "coefficient": float(coefficient)} for feature, coefficient in zip(names, coefficients)]
    return {"model_type": metadata["model_type"],
            "top_positive": sorted(values, key=lambda value: value["coefficient"], reverse=True)[:10],
            "top_negative": sorted(values, key=lambda value: value["coefficient"])[:10],
            "notice": "Model coefficients describe model association and are not clinical causal effects."}
